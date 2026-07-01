"""Thin wrapper around the Polymarket CLOB for market lookup and order
placement. All real order placement is gated by CONFIG.dry_run.
"""

import logging
from dataclasses import dataclass

import requests

from src.config import CONFIG

log = logging.getLogger(__name__)

GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"

_clob_client = None


@dataclass
class Market:
    condition_id: str
    question: str
    yes_token_id: str
    no_token_id: str
    yes_price: float


def find_market(query: str, limit: int = 20) -> Market | None:
    """Client-side keyword match over active Polymarket markets. The Gamma
    API's filter params change occasionally, so this fetches active/open
    markets and ranks them by keyword overlap rather than relying on an
    undocumented search param.
    """
    resp = requests.get(
        GAMMA_MARKETS_URL,
        params={"active": "true", "closed": "false", "limit": 200},
        timeout=20,
    )
    resp.raise_for_status()
    markets = resp.json()

    query_words = {w.lower() for w in query.split() if len(w) > 2}
    if not query_words:
        return None

    best, best_score = None, 0
    for m in markets:
        question = m.get("question", "")
        score = sum(1 for w in query_words if w in question.lower())
        if score > best_score:
            best, best_score = m, score

    if not best or best_score == 0:
        return None

    tokens = best.get("clobTokenIds") or best.get("tokens") or []
    outcome_prices = best.get("outcomePrices") or []
    if isinstance(tokens, str):
        import json as _json

        tokens = _json.loads(tokens)
    if isinstance(outcome_prices, str):
        import json as _json

        outcome_prices = _json.loads(outcome_prices)

    if len(tokens) < 2:
        return None

    yes_price = float(outcome_prices[0]) if outcome_prices else 0.5

    return Market(
        condition_id=best.get("conditionId", ""),
        question=best.get("question", ""),
        yes_token_id=tokens[0],
        no_token_id=tokens[1],
        yes_price=yes_price,
    )


def _get_clob_client():
    global _clob_client
    if _clob_client is None:
        from py_clob_client.client import ClobClient

        _clob_client = ClobClient(
            CONFIG.polymarket_clob_host,
            key=CONFIG.polymarket_private_key,
            chain_id=CONFIG.polymarket_chain_id,
            funder=CONFIG.polymarket_funder_address,
        )
        _clob_client.set_api_creds(_clob_client.create_or_derive_api_creds())
    return _clob_client


def place_order(market: Market, side: str, price: float, size_usd: float) -> dict:
    """Places a GTC limit order. Returns a dict describing the (real or
    simulated) order. Never called with real effect unless CONFIG.dry_run
    is False.
    """
    token_id = market.yes_token_id if side == "YES" else market.no_token_id
    shares = round(size_usd / max(price, 0.01), 2)

    if CONFIG.dry_run:
        log.info(
            "[DRY RUN] Would place order: market=%r side=%s price=%s shares=%s (~$%.2f)",
            market.question, side, price, shares, size_usd,
        )
        return {
            "dry_run": True,
            "market": market.question,
            "side": side,
            "price": price,
            "shares": shares,
            "size_usd": size_usd,
        }

    from py_clob_client.clob_types import OrderArgs
    from py_clob_client.order_builder.constants import BUY

    client = _get_clob_client()
    order_args = OrderArgs(token_id=token_id, price=price, size=shares, side=BUY)
    signed_order = client.create_order(order_args)
    from py_clob_client.clob_types import OrderType

    result = client.post_order(signed_order, OrderType.GTC)
    log.info("Placed live order: %s", result)
    return {"dry_run": False, **result}
