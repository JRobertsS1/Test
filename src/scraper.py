"""Scraper for eventual.news.

NOTE: eventual.news returned HTTP 403 to a plain fetch during development
(likely bot/Cloudflare protection), so the exact HTML structure could not
be inspected. The CSS selectors below are best-effort guesses based on
common news-site markup. Inspect the live page yourself (view-source) and
adjust ARTICLE_SELECTORS / SHOW_SELECTORS before relying on this in
production -- a selector mismatch just means zero items found, not a
crash, but you should verify it's actually finding content.
"""

import logging
from dataclasses import dataclass
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass
class ContentItem:
    kind: str  # "article" | "show"
    title: str
    url: str
    summary: str = ""
    media_url: str = ""  # for shows: video/audio URL if directly discoverable


def fetch_html(url: str, timeout: int = 20) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp.text


def parse_latest_content(html: str, base_url: str) -> list[ContentItem]:
    soup = BeautifulSoup(html, "lxml")
    items: list[ContentItem] = []

    for link in soup.select("article a[href], a.post-card[href], a[href*='/show'], a[href*='/episode']"):
        href = link.get("href")
        if not href:
            continue
        title = link.get_text(strip=True) or link.get("title", "")
        if not title:
            continue
        full_url = urljoin(base_url, href)
        kind = "show" if any(k in href for k in ("/show", "/episode", "/watch")) else "article"
        items.append(ContentItem(kind=kind, title=title, url=full_url))

    # De-dupe while preserving order.
    seen = set()
    deduped = []
    for item in items:
        if item.url in seen:
            continue
        seen.add(item.url)
        deduped.append(item)
    return deduped


def fetch_article_text(url: str) -> str:
    html = fetch_html(url)
    soup = BeautifulSoup(html, "lxml")
    body = soup.select_one("article") or soup.select_one("main") or soup
    paragraphs = [p.get_text(strip=True) for p in body.find_all("p")]
    return "\n\n".join(p for p in paragraphs if p)


def fetch_show_media_url(url: str) -> str:
    """Best-effort extraction of a playable/downloadable media URL from a
    show page (e.g. an embedded YouTube iframe or <video> tag).
    """
    html = fetch_html(url)
    soup = BeautifulSoup(html, "lxml")

    iframe = soup.select_one("iframe[src*='youtube'], iframe[src*='vimeo']")
    if iframe and iframe.get("src"):
        return iframe["src"]

    video = soup.select_one("video source[src], video[src]")
    if video:
        return video.get("src", "")

    return ""


def get_latest_items() -> list[ContentItem]:
    from src.config import CONFIG

    html = fetch_html(CONFIG.eventual_news_url)
    return parse_latest_content(html, CONFIG.eventual_news_url)
