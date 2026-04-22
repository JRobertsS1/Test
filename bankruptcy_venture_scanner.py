#!/usr/bin/env python3
"""
Bankruptcy Venture Scanner

Scans PACER (via CourtListener, a free public PACER mirror) for companies in
bankruptcy that hold venture capital assets — portfolio companies, LP interests,
preferred stock, convertible notes, SAFEs, etc. — and surfaces 363 asset sale
opportunities your venture fund can bid on.

Usage:
    python bankruptcy_venture_scanner.py
    python bankruptcy_venture_scanner.py --days 90 --query "corporate venture"

Environment variables:
    ANTHROPIC_API_KEY        Required. Your Anthropic API key.
    COURTLISTENER_TOKEN      Optional. Raises CourtListener rate limits significantly.
                             Register free at https://www.courtlistener.com/sign-in/
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta

import httpx
import anthropic

# ── CourtListener endpoints ────────────────────────────────────────────────────
CL_BASE = "https://www.courtlistener.com/api/rest/v4"
CL_SEARCH = f"{CL_BASE}/search/"
CL_STORAGE = "https://storage.courtlistener.com"

USER_AGENT = (
    "BankruptcyVentureScanner/1.0 (legal research tool; "
    "github.com/jrobertss1/test)"
)

# ── Tool definitions for Claude ────────────────────────────────────────────────
TOOLS = [
    {
        "name": "search_bankruptcy_cases",
        "description": (
            "Full-text search CourtListener (PACER mirror) for bankruptcy dockets "
            "matching the given keywords. Returns case names, docket IDs, courts, "
            "filing dates, and a snippet from the matching text. Use venture/investment "
            "terminology to surface companies that hold startup equity or fund interests."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Boolean-capable search string. Examples: "
                        "'venture capital portfolio company', "
                        "'startup investments equity holdings', "
                        "'corporate venture arm'"
                    ),
                },
                "days_back": {
                    "type": "integer",
                    "description": "How many days back to search (default 180).",
                    "default": 180,
                },
                "search_type": {
                    "type": "string",
                    "enum": ["d", "r"],
                    "description": (
                        "'d' searches docket names/summaries (fast, broad). "
                        "'r' searches full RECAP document text (slower, deeper). "
                        "Default 'd'."
                    ),
                    "default": "d",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_docket_entries",
        "description": (
            "Retrieve the list of docket entries for a specific bankruptcy case. "
            "Use this after identifying a promising case to see what documents have "
            "been filed (asset schedules, sale motions, bidding procedures, orders)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "docket_id": {
                    "type": "string",
                    "description": "CourtListener numeric docket ID.",
                },
                "filter_term": {
                    "type": "string",
                    "description": (
                        "Optional keyword to filter entries by description "
                        "(e.g. '363', 'sale', 'schedule', 'bidding', 'auction')."
                    ),
                },
            },
            "required": ["docket_id"],
        },
    },
    {
        "name": "search_363_sales",
        "description": (
            "Search PACER full-text for 363 asset sale motions and bidding procedure "
            "orders that involve venture/investment assets. These are the actual "
            "biddable opportunities — stalking horse bids, auctions, and credit bids "
            "for startup equity, LP interests, and portfolio companies."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Search combining venture asset terms with sale terms. "
                        "Example: 'venture portfolio 363 sale bidding procedures auction'"
                    ),
                },
                "days_back": {
                    "type": "integer",
                    "description": "Days back to search (default 90).",
                    "default": 90,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_document_text",
        "description": (
            "Fetch the plain text of a specific PACER document from CourtListener. "
            "Use this to read the full content of a schedule of assets, 363 sale motion, "
            "or bidding procedures order so you can extract portfolio holdings, "
            "bid deadlines, auction dates, and minimum bid amounts."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "CourtListener RECAP document numeric ID.",
                },
            },
            "required": ["document_id"],
        },
    },
    {
        "name": "get_case_summary",
        "description": (
            "Fetch metadata about a specific bankruptcy docket — case name, chapter, "
            "court, attorneys, filing date, and status. Use to confirm whether a "
            "case is Chapter 11 (reorganization) or Chapter 7 (liquidation) and "
            "to get debtor's counsel contact information."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "docket_id": {
                    "type": "string",
                    "description": "CourtListener numeric docket ID.",
                },
            },
            "required": ["docket_id"],
        },
    },
]

# ── HTTP helpers ───────────────────────────────────────────────────────────────

_http_client: httpx.Client | None = None


def _get_client() -> httpx.Client:
    global _http_client
    if _http_client is None:
        headers = {"User-Agent": USER_AGENT}
        token = os.environ.get("COURTLISTENER_TOKEN", "")
        if token:
            headers["Authorization"] = f"Token {token}"
        _http_client = httpx.Client(headers=headers, timeout=30.0)
    return _http_client


def _get(url: str, params: dict | None = None) -> dict:
    """GET with simple retry + rate-limit backoff."""
    for attempt in range(4):
        try:
            resp = _get_client().get(url, params=params)
            if resp.status_code == 429:
                wait = int(resp.headers.get("Retry-After", 10))
                print(f"  [Rate limited — waiting {wait}s]", flush=True)
                time.sleep(wait)
                continue
            if resp.status_code == 404:
                return {"error": "Not found", "status_code": 404}
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            if attempt == 3:
                return {"error": str(exc), "status_code": exc.response.status_code}
            time.sleep(2 ** attempt)
        except Exception as exc:
            if attempt == 3:
                return {"error": str(exc)}
            time.sleep(2 ** attempt)
    return {"error": "Max retries exceeded"}


# ── Tool implementations ───────────────────────────────────────────────────────

def _fmt_case_url(path: str) -> str:
    if not path:
        return ""
    return f"https://www.courtlistener.com{path}" if not path.startswith("http") else path


def search_bankruptcy_cases(
    query: str, days_back: int = 180, search_type: str = "d"
) -> dict:
    date_min = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    params = {
        "q": query,
        "type": search_type,
        "filed_after": date_min,
        "order_by": "score desc",
        "format": "json",
    }
    data = _get(CL_SEARCH, params)
    if "error" in data:
        return data

    results = data.get("results", [])
    cases = []
    for r in results[:25]:
        cases.append(
            {
                "case_name": r.get("case_name") or r.get("caseName", "Unknown"),
                "docket_id": r.get("docket_id") or r.get("id"),
                "court": r.get("court_id") or r.get("court", ""),
                "date_filed": r.get("date_filed"),
                "docket_number": r.get("docket_number"),
                "chapter": r.get("chapter"),
                "snippet": (r.get("snippet") or "")[:400],
                "url": _fmt_case_url(r.get("absolute_url", "")),
            }
        )

    return {
        "total_found": data.get("count", 0),
        "returned": len(cases),
        "date_range_searched": f"Last {days_back} days (from {date_min})",
        "cases": cases,
    }


def get_docket_entries(docket_id: str, filter_term: str | None = None) -> dict:
    params = {
        "docket__id": docket_id,
        "order_by": "-date_filed",
        "format": "json",
    }
    data = _get(f"{CL_BASE}/docket-entries/", params)
    if "error" in data:
        return data

    entries = data.get("results", [])
    if filter_term:
        fl = filter_term.lower()
        entries = [
            e for e in entries if fl in (e.get("description") or "").lower()
        ]

    formatted = []
    for e in entries[:40]:
        docs = [
            {
                "document_id": str(d.get("id", "")),
                "document_number": d.get("document_number"),
                "description": d.get("description", ""),
                "is_available": d.get("is_available", False),
                "page_count": d.get("page_count"),
            }
            for d in e.get("recap_documents", [])
        ]
        formatted.append(
            {
                "entry_number": e.get("entry_number"),
                "date_filed": e.get("date_filed"),
                "description": (e.get("description") or "")[:300],
                "documents": docs,
            }
        )

    return {
        "docket_id": docket_id,
        "total_entries": data.get("count", 0),
        "entries_returned": len(formatted),
        "filter_applied": filter_term,
        "entries": formatted,
    }


def search_363_sales(query: str, days_back: int = 90) -> dict:
    date_min = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%d")
    # Full-text document search for 363 sales
    params = {
        "q": f'({query}) AND ("363" OR "stalking horse" OR "bidding procedures" OR "auction")',
        "type": "r",
        "filed_after": date_min,
        "order_by": "score desc",
        "format": "json",
    }
    data = _get(CL_SEARCH, params)
    if "error" in data:
        return data

    results = data.get("results", [])
    filings = []
    for r in results[:25]:
        filings.append(
            {
                "case_name": r.get("case_name") or r.get("caseName", "Unknown"),
                "docket_id": r.get("docket_id"),
                "document_id": str(r.get("id", "")),
                "court": r.get("court_id") or r.get("court", ""),
                "date_filed": r.get("date_filed"),
                "description": (r.get("description") or "")[:200],
                "snippet": (r.get("snippet") or "")[:500],
                "url": _fmt_case_url(r.get("absolute_url", "")),
            }
        )

    return {
        "total_found": data.get("count", 0),
        "returned": len(filings),
        "date_range_searched": f"Last {days_back} days",
        "filings": filings,
    }


def get_document_text(document_id: str) -> dict:
    data = _get(f"{CL_BASE}/recap-documents/{document_id}/")
    if "error" in data:
        return data

    plain_text = data.get("plain_text") or ""

    # If text not embedded, try storage URL
    if not plain_text:
        for key in ("filepath_local", "filepath_ia"):
            path = data.get(key) or ""
            if path:
                storage_url = f"{CL_STORAGE}/{path}"
                try:
                    resp = _get_client().get(storage_url, timeout=20)
                    if resp.status_code == 200:
                        plain_text = resp.text
                        break
                except Exception:
                    pass

    MAX_TEXT = 40_000  # chars — enough to hold a multi-page motion
    truncated = len(plain_text) > MAX_TEXT

    return {
        "document_id": document_id,
        "description": data.get("description", ""),
        "date_filed": data.get("date_filed"),
        "page_count": data.get("page_count"),
        "is_available": data.get("is_available", False),
        "text_length": len(plain_text),
        "truncated": truncated,
        "text": plain_text[:MAX_TEXT],
        "courtlistener_url": (
            f"https://www.courtlistener.com/recap-documents/{document_id}/"
        ),
    }


def get_case_summary(docket_id: str) -> dict:
    data = _get(f"{CL_BASE}/dockets/{docket_id}/")
    if "error" in data:
        return data

    # Extract attorney/party info if present
    parties = data.get("parties", [])
    attorneys = []
    for party in parties[:10]:
        for atty in party.get("attorneys", []):
            attorneys.append(
                {
                    "name": atty.get("name", ""),
                    "roles": atty.get("roles", []),
                    "contact": atty.get("contact_raw", ""),
                }
            )

    return {
        "docket_id": docket_id,
        "case_name": data.get("case_name", "Unknown"),
        "case_number": data.get("docket_number", ""),
        "court": data.get("court", ""),
        "chapter": data.get("chapter"),
        "date_filed": data.get("date_filed"),
        "date_terminated": data.get("date_terminated"),
        "nature_of_suit": data.get("nature_of_suit", ""),
        "cause": data.get("cause", ""),
        "assigned_to": data.get("assigned_to_str", ""),
        "trustee": data.get("trustee_str", ""),
        "status": "Terminated" if data.get("date_terminated") else "Active",
        "attorneys": attorneys[:15],
        "url": _fmt_case_url(data.get("absolute_url", "")),
        "pacer_url": data.get("pacer_url", ""),
    }


# ── Tool dispatch ──────────────────────────────────────────────────────────────

_HANDLERS = {
    "search_bankruptcy_cases": lambda i: search_bankruptcy_cases(**i),
    "get_docket_entries": lambda i: get_docket_entries(**i),
    "search_363_sales": lambda i: search_363_sales(**i),
    "get_document_text": lambda i: get_document_text(**i),
    "get_case_summary": lambda i: get_case_summary(**i),
}


def _dispatch(name: str, inputs: dict) -> str:
    handler = _HANDLERS.get(name)
    if not handler:
        return json.dumps({"error": f"Unknown tool: {name}"})
    try:
        result = handler(inputs)
        return json.dumps(result, indent=2, default=str)
    except Exception as exc:
        return json.dumps({"error": f"Tool error: {exc}"})


# ── System prompt ──────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """You are a bankruptcy investment analyst embedded in a venture fund.

Your mission: scan PACER bankruptcy filings to find companies in Chapter 11 or Chapter 7
that hold venture assets — startup equity, LP interests in venture funds, preferred stock,
convertible notes, SAFEs, corporate venture portfolios — and identify whether those assets
can be acquired via a 363 sale.

## What makes a great lead
- A **corporate venture arm** in bankruptcy (e.g., a tech company that ran a CVC fund)
- A **holding company** with startup equity on its balance sheet
- A **VC fund itself** in wind-down selling LP interests
- A **bankrupt company** that accepted startup equity as consideration in a deal
- Any **363 sale motion** explicitly listing startup equity, fund interests, or portfolio companies

## Search strategy (run these in parallel or sequence)
1. Broad docket search: "venture capital portfolio company" (type=d)
2. Broad docket search: "startup investments equity holdings corporate venture" (type=d)
3. Docket search: "investment portfolio LP interest fund holdings" (type=d)
4. 363 sale document search: "venture portfolio 363 bidding procedures"
5. 363 sale document search: "startup equity preferred stock sale motion"
6. For every promising case: call get_case_summary, then get_docket_entries filtered by
   "363" or "sale" or "schedule" to find the right documents
7. For key documents (schedules of assets, sale motions): call get_document_text and
   extract holdings, bid deadlines, auction dates, minimum bids, and counsel contacts

## What to extract from documents
From **schedules of assets** (Official Form 106A/B or Schedule A/B):
  - Names of investee companies / portfolio companies
  - Type of security (preferred stock, common, LP interest, convertible note, SAFE)
  - Stated value or cost basis
  - Ownership percentage

From **363 sale motions**:
  - Description of assets being sold
  - Stalking horse bidder and stalking horse bid amount
  - Minimum overbid increment
  - Bid deadline (exact date)
  - Auction date (exact date)
  - Sale hearing date
  - Debtor's counsel name, firm, email, phone
  - Process agent / investment banker contact

## Output format (after your research)
Produce a structured report with these sections:

### 🔴 ACTIVE OPPORTUNITIES (bid deadlines within 60 days)
For each:
  - Case: [name] | [court] | [docket number]
  - Chapter: 11 / 7
  - Venture Assets: [what's being sold]
  - Estimated Value: [if mentioned]
  - Stalking Horse: [amount, if any]
  - Bid Deadline: [date]
  - Auction Date: [date]
  - Sale Hearing: [date]
  - Contact: [debtor's counsel or banker]
  - CourtListener URL: [link]
  - Action: [what the fund must do to participate]

### 🟡 EMERGING / MONITOR (no sale yet, but venture assets confirmed)
  - Case + court + docket
  - Why it's interesting (what venture assets)
  - Status (what stage of case)
  - Next step to watch

### 📋 FULL CASE LIST
  - All cases reviewed, one line each, with disposition

Be precise with dates. Flag any bid deadline within 30 days as URGENT.
If CourtListener doesn't have a document's text, note the PACER docket number so the
user can pull it directly via PACER.gov.
"""

# ── Agent loop ─────────────────────────────────────────────────────────────────

def run_scanner(extra_query: str = "", days_back: int = 180) -> None:
    client = anthropic.Anthropic()

    print("=" * 72)
    print("  BANKRUPTCY VENTURE SCANNER")
    print(f"  Powered by CourtListener (PACER) + Claude Opus")
    print(f"  Scanning last {days_back} days of bankruptcy filings")
    print("=" * 72)
    print()

    user_msg = (
        f"Please scan PACER for bankrupt companies holding venture assets. "
        f"Search window: last {days_back} days.\n\n"
        "Run at minimum these searches:\n"
        "1. search_bankruptcy_cases(query='venture capital portfolio company investments', days_back=" + str(days_back) + ")\n"
        "2. search_bankruptcy_cases(query='corporate venture arm startup equity holdings', days_back=" + str(days_back) + ")\n"
        "3. search_bankruptcy_cases(query='investment portfolio LP interest fund', days_back=" + str(days_back) + ")\n"
        "4. search_363_sales(query='venture portfolio startup equity preferred stock', days_back=90)\n"
        "5. search_363_sales(query='investment portfolio LP interest fund bidding', days_back=90)\n\n"
        "For every case that looks promising, drill into its docket entries and key documents.\n"
        + (f"\nAdditional search focus: {extra_query}" if extra_query else "")
        + "\n\nAfter research, deliver the full structured report."
    )

    messages: list[dict] = [{"role": "user", "content": user_msg}]
    tool_round = 0
    MAX_ROUNDS = 30  # hard safety cap

    while tool_round < MAX_ROUNDS:
        response = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=8096,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            print("\n" + "=" * 72)
            print("  SCAN COMPLETE")
            print("=" * 72 + "\n")
            for block in response.content:
                if hasattr(block, "text"):
                    print(block.text)
            break

        if response.stop_reason == "tool_use":
            tool_round += 1
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tool_input_preview = json.dumps(block.input)[:120]
                print(
                    f"  [{tool_round:02d}] {block.name}({tool_input_preview}...)",
                    flush=True,
                )
                raw_result = _dispatch(block.name, block.input)
                # Show a short preview in terminal
                try:
                    parsed = json.loads(raw_result)
                    count = parsed.get("total_found") or parsed.get("entries_returned") or parsed.get("returned") or ""
                    preview = f"  → {count} results" if count else ""
                    if "error" in parsed:
                        preview = f"  → ERROR: {parsed['error']}"
                    elif "case_name" in parsed:
                        preview = f"  → {parsed['case_name']}"
                    print(preview, flush=True)
                except Exception:
                    pass

                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": raw_result,
                    }
                )
            messages.append({"role": "user", "content": tool_results})
        else:
            print(f"Unexpected stop reason: {response.stop_reason}")
            break

    if tool_round >= MAX_ROUNDS:
        print(f"\n[Reached {MAX_ROUNDS}-round limit — requesting final summary]")
        messages.append(
            {
                "role": "user",
                "content": (
                    "You've hit the research limit. Summarise every venture asset "
                    "opportunity and 363 sale you've found so far using the full "
                    "structured report format."
                ),
            }
        )
        response = client.messages.create(
            model="claude-opus-4-7",
            max_tokens=8096,
            system=SYSTEM_PROMPT,
            messages=messages,
        )
        for block in response.content:
            if hasattr(block, "text"):
                print(block.text)


# ── CLI ────────────────────────────────────────────────────────────────────────

def _check_env() -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "Error: ANTHROPIC_API_KEY environment variable not set.\n"
            "Export it before running:\n"
            "  export ANTHROPIC_API_KEY=sk-ant-...",
            file=sys.stderr,
        )
        sys.exit(1)
    if not os.environ.get("COURTLISTENER_TOKEN"):
        print(
            "Warning: COURTLISTENER_TOKEN not set. "
            "You may hit rate limits quickly.\n"
            "Register free at https://www.courtlistener.com/sign-in/ "
            "to get a token.\n",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scan PACER for bankrupt companies with venture holdings."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=180,
        metavar="N",
        help="Search bankruptcy cases filed in the last N days (default 180).",
    )
    parser.add_argument(
        "--query",
        type=str,
        default="",
        metavar="TERMS",
        help="Extra search terms to layer on top of the default scan.",
    )
    args = parser.parse_args()

    _check_env()
    run_scanner(extra_query=args.query, days_back=args.days)


if __name__ == "__main__":
    main()
