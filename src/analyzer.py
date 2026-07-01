"""Turns article/transcript text into a structured trade signal using Claude."""

import json
import logging
from dataclasses import dataclass

from anthropic import Anthropic

from src.config import CONFIG

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You analyze news content for a Polymarket trading bot.
Given the title and body text of an article or show transcript from a
prediction-market-focused news outlet, decide whether it contains a clear,
well-supported signal about the likely outcome of a specific, existing
Polymarket market.

Be conservative: most content will NOT contain a clear enough signal to
trade on. Only flag something as relevant if the content makes a specific,
falsifiable claim about a real-world event that plausibly has a matching
Polymarket market (e.g. an election, a rate decision, a sports outcome, a
confirmed announcement) -- not vague commentary or opinion.

Respond with ONLY a JSON object, no other text, matching this shape:
{
  "relevant": bool,
  "market_search_query": string,   // short keyword query to find the matching Polymarket market, "" if not relevant
  "side": "YES" | "NO" | "",       // which side the signal supports
  "confidence": number,            // 0.0-1.0, how confident you are this is a correct, tradeable signal
  "reasoning": string               // 1-3 sentences explaining the call
}
"""


@dataclass
class TradeSignal:
    relevant: bool
    market_search_query: str
    side: str
    confidence: float
    reasoning: str

    @classmethod
    def none(cls, reasoning: str = "") -> "TradeSignal":
        return cls(relevant=False, market_search_query="", side="", confidence=0.0, reasoning=reasoning)


def analyze(title: str, body: str) -> TradeSignal:
    if not CONFIG.anthropic_api_key:
        log.warning("ANTHROPIC_API_KEY not set; skipping analysis.")
        return TradeSignal.none("No Anthropic API key configured.")

    client = Anthropic(api_key=CONFIG.anthropic_api_key)
    user_content = f"TITLE: {title}\n\nBODY:\n{body[:12000]}"

    message = client.messages.create(
        model=CONFIG.anthropic_model,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_content}],
    )

    raw_text = "".join(block.text for block in message.content if block.type == "text")
    try:
        parsed = json.loads(raw_text)
        return TradeSignal(
            relevant=bool(parsed.get("relevant", False)),
            market_search_query=parsed.get("market_search_query", ""),
            side=parsed.get("side", ""),
            confidence=float(parsed.get("confidence", 0.0)),
            reasoning=parsed.get("reasoning", ""),
        )
    except (json.JSONDecodeError, TypeError, ValueError):
        log.error("Failed to parse analyzer response: %s", raw_text)
        return TradeSignal.none("Failed to parse analyzer response.")
