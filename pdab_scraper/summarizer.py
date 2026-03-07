"""Summarization engine using Claude API for PDAB hearing content."""

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)


def get_client():
    """Get an Anthropic client. Raises if no API key is set."""
    try:
        import anthropic
        return anthropic.Anthropic()
    except Exception as e:
        logger.error(f"Failed to initialize Anthropic client: {e}")
        raise RuntimeError(
            "Set ANTHROPIC_API_KEY environment variable to enable AI summarization. "
            "Get a key at https://console.anthropic.com/"
        ) from e


def summarize_hearing(hearing: dict, documents: list[dict] = None) -> dict:
    """Summarize a single hearing using Claude.

    Returns a dict with keys: summary, drugs_discussed, key_decisions, public_comments_summary
    """
    client = get_client()

    # Build context from available hearing data
    context_parts = [
        f"State: {hearing.get('state', 'Unknown')}",
        f"Date: {hearing.get('date', 'Unknown')}",
        f"Title: {hearing.get('title', 'Unknown')}",
    ]

    for field, label in [
        ("agenda_text", "Agenda"),
        ("minutes_text", "Minutes"),
    ]:
        if hearing.get(field):
            context_parts.append(f"\n{label}:\n{hearing[field][:8000]}")

    if documents:
        for doc in documents:
            if doc.get("content_text"):
                context_parts.append(
                    f"\nDocument ({doc.get('doc_type', 'unknown')}) - {doc.get('title', '')}:\n"
                    f"{doc['content_text'][:4000]}"
                )

    context = "\n".join(context_parts)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{
            "role": "user",
            "content": f"""Analyze this Prescription Drug Affordability Board (PDAB) hearing record and provide a structured summary.

{context}

Respond in this exact format:

SUMMARY:
[2-4 sentence summary of the hearing, including key topics discussed and any actions taken]

DRUGS_DISCUSSED:
[Comma-separated list of drug names discussed, or "None identified" if unclear]

KEY_DECISIONS:
[Bulleted list of key decisions, votes, or actions taken. Use "- " prefix for each item. Write "None identified" if unclear]

PUBLIC_COMMENTS:
[Summary of public comments/testimony themes, or "None identified" if no public comment info available]"""
        }],
    )

    response_text = message.content[0].text
    result = _parse_summary_response(response_text)
    return result


def summarize_search_results(hearings: list[dict], query: str) -> str:
    """Summarize a set of search results in the context of a query."""
    client = get_client()

    hearing_summaries = []
    for h in hearings[:20]:  # Limit to 20 hearings for context
        parts = [f"- {h.get('state', '?')} | {h.get('date', '?')} | {h.get('title', '?')}"]
        if h.get("summary"):
            parts.append(f"  Summary: {h['summary'][:200]}")
        if h.get("drugs_discussed"):
            parts.append(f"  Drugs: {h['drugs_discussed']}")
        if h.get("key_decisions"):
            parts.append(f"  Decisions: {h['key_decisions'][:200]}")
        hearing_summaries.append("\n".join(parts))

    context = "\n\n".join(hearing_summaries)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{
            "role": "user",
            "content": f"""You are an expert analyst of Prescription Drug Affordability Board (PDAB) proceedings across US states.

A user searched for: "{query}"

Here are the matching hearing records:

{context}

Provide a comprehensive summary that:
1. Directly answers what the user is looking for
2. Highlights patterns and trends across states
3. Notes any key decisions or upcoming actions
4. Identifies which drugs are most relevant to the query

Be specific and cite dates and states. Keep it concise but thorough."""
        }],
    )

    return message.content[0].text


def summarize_drug_history(hearings: list[dict], drug_name: str) -> str:
    """Summarize the complete PDAB history for a specific drug."""
    client = get_client()

    timeline = []
    for h in sorted(hearings, key=lambda x: x.get("date", "")):
        parts = [f"- {h.get('date', '?')} [{h.get('state', '?')}]: {h.get('title', '?')}"]
        if h.get("summary"):
            parts.append(f"  {h['summary'][:300]}")
        if h.get("key_decisions"):
            parts.append(f"  Decisions: {h['key_decisions'][:200]}")
        timeline.append("\n".join(parts))

    context = "\n\n".join(timeline)

    message = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{
            "role": "user",
            "content": f"""Analyze the complete PDAB (Prescription Drug Affordability Board) history for the drug "{drug_name}" across all states.

Timeline of relevant hearings:

{context}

Provide:
1. A timeline summary of key events for this drug across all PDABs
2. Current status in each state (under review, UPL set, pending, etc.)
3. Key stakeholder positions or concerns raised
4. Likely next steps based on the trajectory

Be specific with dates and state references."""
        }],
    )

    return message.content[0].text


def _parse_summary_response(text: str) -> dict:
    """Parse the structured summary response into a dict."""
    result = {
        "summary": "",
        "drugs_discussed": "",
        "key_decisions": "",
        "public_comments_summary": "",
    }

    sections = {
        "SUMMARY:": "summary",
        "DRUGS_DISCUSSED:": "drugs_discussed",
        "KEY_DECISIONS:": "key_decisions",
        "PUBLIC_COMMENTS:": "public_comments_summary",
    }

    current_key = None
    current_lines = []

    for line in text.split("\n"):
        stripped = line.strip()
        matched = False
        for marker, key in sections.items():
            if stripped.startswith(marker):
                if current_key:
                    result[current_key] = "\n".join(current_lines).strip()
                current_key = key
                # Check if content is on the same line
                rest = stripped[len(marker):].strip()
                current_lines = [rest] if rest else []
                matched = True
                break
        if not matched and current_key:
            current_lines.append(line.rstrip())

    if current_key:
        result[current_key] = "\n".join(current_lines).strip()

    return result
