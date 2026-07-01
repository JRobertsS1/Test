import logging

from src.config import CONFIG
from src.state import State

log = logging.getLogger(__name__)


class RiskLimitExceeded(Exception):
    pass


def sized_trade_usd(state: State) -> float:
    """Returns the USD amount allowed for the next trade, respecting both
    the per-trade cap and whatever daily budget remains. Returns 0 if no
    budget remains.
    """
    remaining_daily = max(0.0, CONFIG.max_daily_usd - state.daily_spend_usd())
    return max(0.0, min(CONFIG.max_trade_usd, remaining_daily))


def reserve(state: State, amount_usd: float) -> None:
    """Records spend against the daily budget. Call only after a trade is
    actually (or, in dry-run, hypothetically) placed.
    """
    if amount_usd <= 0:
        return
    remaining_daily = CONFIG.max_daily_usd - state.daily_spend_usd()
    if amount_usd > remaining_daily + 1e-9:
        raise RiskLimitExceeded(
            f"Trade of ${amount_usd:.2f} would exceed remaining daily budget of ${remaining_daily:.2f}"
        )
    if amount_usd > CONFIG.max_trade_usd + 1e-9:
        raise RiskLimitExceeded(
            f"Trade of ${amount_usd:.2f} exceeds per-trade cap of ${CONFIG.max_trade_usd:.2f}"
        )
    state.add_spend(amount_usd)
