# eventual.news → Polymarket US trading bot

Polls [eventual.news](https://eventual.news/) for new articles and show
episodes, analyzes the content with Claude to look for a tradeable signal
about an existing Polymarket market, and (optionally) places an order on
Polymarket US.

## ⚠️ Read this before doing anything else

This bot can place real trades with real money, triggered automatically by
an AI's interpretation of scraped web content and a locally-generated
transcript of a video/audio show. That interpretation can be wrong — a
misread headline, a bad transcription, a scraper picking up the wrong
element, or the model misjudging a market's actual resolution criteria can
all produce a bad trade. There is no human review step in the live path.

Guardrails built in:
- **`DRY_RUN=true` by default.** The bot logs exactly what it *would* have
  traded — market, side, price, size — without sending any order. Watch
  these logs for a while before going live.
- **Per-trade and daily USD caps** (`MAX_TRADE_USD`, `MAX_DAILY_USD`),
  enforced in `src/risk_manager.py` regardless of dry-run status.
- **Minimum confidence threshold** (`MIN_CONFIDENCE`) below which no trade
  is attempted.

You are solely responsible for: verifying this behaves the way you expect
in dry-run before flipping it live, the funds in the wallet you connect,
and complying with Polymarket US's terms of service (including any rules
around automated trading) and applicable law. This is not financial
advice and comes with no warranty.

## How it works

1. `src/scraper.py` polls `EVENTUAL_NEWS_URL` every `POLL_INTERVAL_SECONDS`
   (default 300s / 5 minutes) and parses out new articles and show links.

   **Note:** a plain HTTP fetch to eventual.news returned a 403 during
   development (likely bot/CDN protection), so the page structure could
   not be inspected directly. The CSS selectors in `scraper.py` are
   best-effort guesses at common news-site markup — open the live site's
   page source yourself and adjust `parse_latest_content` /
   `fetch_show_media_url` to match the real DOM before relying on this. If
   403s persist even with browser-like headers, you'll likely need a
   headless-browser fetch (e.g. Playwright) instead of `requests`.

2. New articles: `scraper.fetch_article_text` pulls the body text.
   New shows: `src/transcriber.py` downloads the show's audio (via
   `yt-dlp`) and transcribes it locally (via `faster-whisper`, CPU by
   default — no third-party transcription API/key required).

3. `src/analyzer.py` sends the title + body/transcript to Claude
   (`ANTHROPIC_MODEL`, defaults to `claude-sonnet-5`) and asks for a
   structured verdict: is there a clear, tradeable signal, which market it
   relates to, which side, and a confidence score.

4. If relevant and above `MIN_CONFIDENCE`, `src/polymarket_client.py`
   looks up the matching open market on Polymarket's Gamma API by keyword
   overlap, sizes the trade via `src/risk_manager.py`, and places a GTC
   limit order through the official `py-clob-client` CLOB client (or logs
   a simulated order if `DRY_RUN=true`).

5. Processed URLs and today's spend are persisted to `data/state.json` so
   restarts don't reprocess old content or reset your daily cap.

## Setup

1. Get a KYC-verified Polymarket US account and generate API/wallet
   credentials from the developer portal.
2. Get an Anthropic API key.
3. `cp .env.example .env` and fill in the values. **Never commit `.env`.**
4. Leave `DRY_RUN=true` for your first run.

### Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

### Run with Docker (recommended for a long-running deployment)

```bash
docker compose up -d --build
docker compose logs -f
```

This chat/coding session cannot stay online to run the bot continuously —
deploy it on your own server or VPS so it keeps polling every 5 minutes
unattended. `docker-compose.yml` sets `restart: unless-stopped` so it
survives reboots.

### Going live

Once you've watched several dry-run cycles and trust the selectors,
transcription quality, and the analyzer's calls, set `DRY_RUN=false` in
`.env` and restart. Start with low `MAX_TRADE_USD` / `MAX_DAILY_USD`
values and raise them only as you gain confidence.

## Tests

```bash
pip install -r requirements.txt
pytest tests/
```

Currently covers the risk-limit logic in `src/risk_manager.py`, since
that's the safety-critical piece.
