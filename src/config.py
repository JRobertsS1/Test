import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    dry_run: bool = _bool("DRY_RUN", True)
    max_trade_usd: float = float(os.getenv("MAX_TRADE_USD", "25"))
    max_daily_usd: float = float(os.getenv("MAX_DAILY_USD", "100"))
    min_confidence: float = float(os.getenv("MIN_CONFIDENCE", "0.75"))

    eventual_news_url: str = os.getenv("EVENTUAL_NEWS_URL", "https://eventual.news/")
    poll_interval_seconds: int = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))

    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5")

    whisper_model_size: str = os.getenv("WHISPER_MODEL_SIZE", "base")

    polymarket_clob_host: str = os.getenv("POLYMARKET_CLOB_HOST", "https://clob.polymarket.com")
    polymarket_private_key: str = os.getenv("POLYMARKET_PRIVATE_KEY", "")
    polymarket_funder_address: str = os.getenv("POLYMARKET_FUNDER_ADDRESS", "")
    polymarket_chain_id: int = int(os.getenv("POLYMARKET_CHAIN_ID", "137"))

    state_file: str = os.getenv("STATE_FILE", "data/state.json")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")


CONFIG = Config()
