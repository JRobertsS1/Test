import logging
import time

from src import polymarket_client, risk_manager, scraper, transcriber
from src.analyzer import analyze
from src.config import CONFIG
from src.state import State

log = logging.getLogger(__name__)


def process_item(item: scraper.ContentItem, state: State) -> None:
    log.info("New %s: %s (%s)", item.kind, item.title, item.url)

    if item.kind == "article":
        body = scraper.fetch_article_text(item.url)
    else:
        media_url = item.media_url or scraper.fetch_show_media_url(item.url)
        if not media_url:
            log.warning("No media URL found for show %s; skipping.", item.url)
            state.mark_seen(item.url)
            return
        body = transcriber.transcribe_show(media_url)

    if not body.strip():
        log.warning("No text extracted for %s; skipping.", item.url)
        state.mark_seen(item.url)
        return

    signal = analyze(item.title, body)
    log.info("Signal: relevant=%s confidence=%.2f query=%r reasoning=%s",
              signal.relevant, signal.confidence, signal.market_search_query, signal.reasoning)

    state.mark_seen(item.url)

    if not signal.relevant or signal.side not in ("YES", "NO"):
        return
    if signal.confidence < CONFIG.min_confidence:
        log.info("Confidence %.2f below threshold %.2f; skipping trade.",
                  signal.confidence, CONFIG.min_confidence)
        return

    market = polymarket_client.find_market(signal.market_search_query)
    if market is None:
        log.info("No matching Polymarket market found for query %r; skipping.",
                  signal.market_search_query)
        return

    size_usd = risk_manager.sized_trade_usd(state)
    if size_usd <= 0:
        log.warning("No trade budget remaining (daily cap reached); skipping.")
        return

    price = market.yes_price if signal.side == "YES" else round(1 - market.yes_price, 2)
    try:
        risk_manager.reserve(state, size_usd)
        polymarket_client.place_order(market, signal.side, price, size_usd)
    except risk_manager.RiskLimitExceeded as e:
        log.warning("Risk limit blocked trade: %s", e)
    except Exception:
        log.exception("Order placement failed for %s", item.url)


def run_once(state: State) -> None:
    try:
        items = scraper.get_latest_items()
    except Exception:
        log.exception("Failed to fetch/parse %s", CONFIG.eventual_news_url)
        return

    new_items = [i for i in items if not state.is_seen(i.url)]
    log.info("Found %d items, %d new.", len(items), len(new_items))

    for item in new_items:
        try:
            process_item(item, state)
        except Exception:
            log.exception("Failed to process %s", item.url)


def run_forever() -> None:
    logging.basicConfig(level=CONFIG.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.info("Starting eventual.news -> Polymarket bot. DRY_RUN=%s poll=%ss",
              CONFIG.dry_run, CONFIG.poll_interval_seconds)
    if CONFIG.dry_run:
        log.warning("Running in DRY RUN mode: no real trades will be placed.")
    else:
        log.warning("LIVE TRADING ENABLED: real orders will be placed with real funds.")

    state = State(CONFIG.state_file)
    while True:
        run_once(state)
        time.sleep(CONFIG.poll_interval_seconds)
