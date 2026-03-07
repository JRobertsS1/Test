"""Scraper for Maryland Prescription Drug Affordability Board hearings."""

import logging
import re
from urllib.parse import urljoin

from pdab_scraper.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


class MarylandScraper(BaseScraper):
    state_name = "Maryland"
    state_code = "MD"
    base_url = "https://pdab.maryland.gov"

    # Known meeting page URL patterns by year
    MEETING_PAGES = {
        "2024": "/Pages/2024-Board-Meeting.aspx",
        "2025": "/Pages/2025-Board-Meeting.aspx",
        "2026": "/Pages/2026-Board-Meeting.aspx",
        "2023": "/Pages/2023-Board-Meeting.aspx",
        "2022": "/2022_board_meeting.html",
        "2021": "/2021_board_meeting.html",
        "2020": "/2020_board_meeting.html",
    }

    # Known document URL patterns
    DOCUMENT_BASE = "/Documents/meetings"

    def scrape_hearings(self) -> list[dict]:
        hearings = []

        # Try scraping the main page first for navigation links
        main_page = self.fetch_page(self.base_url)
        if main_page:
            hearings.extend(self._parse_main_page(main_page))

        # Scrape each known year's meeting page
        for year, path in self.MEETING_PAGES.items():
            url = urljoin(self.base_url, path)
            page = self.fetch_page(url)
            if page:
                year_hearings = self._parse_meeting_page(page, url, year)
                hearings.extend(year_hearings)
                logger.info(f"MD: Found {len(year_hearings)} hearings for {year}")
            else:
                logger.info(f"MD: Could not fetch {year} meeting page at {url}")

        # Also try to discover meeting documents directly
        hearings.extend(self._discover_documents())

        # Deduplicate by (state, date, title)
        seen = set()
        unique = []
        for h in hearings:
            key = (h["state"], h["date"], h["title"])
            if key not in seen:
                seen.add(key)
                unique.append(h)

        return unique

    def _parse_main_page(self, soup) -> list[dict]:
        """Extract hearing info from the main PDAB page."""
        hearings = []
        # Look for meeting announcements on the homepage
        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            text = link.get_text(strip=True)
            if any(kw in text.lower() for kw in ["meeting", "hearing", "agenda", "minutes"]):
                if "board-meeting" in href.lower() or "meeting" in href.lower():
                    date = self.normalize_date(text)
                    if date:
                        hearings.append(self._make_hearing(
                            date=date,
                            title=text,
                            url=urljoin(self.base_url, href),
                        ))
        return hearings

    def _parse_meeting_page(self, soup, page_url: str, year: str) -> list[dict]:
        """Parse a year-specific meeting page for hearing entries."""
        hearings = []
        content = soup.find("div", {"id": "ctl00_PlaceHolderMain_ctl01__ControlWrapper_RichHtmlField"}) or soup.find("main") or soup

        # Strategy: find date patterns and collect associated links
        text_blocks = content.find_all(["p", "div", "li", "h2", "h3", "h4", "tr"])

        current_hearing = None
        for block in text_blocks:
            block_text = block.get_text(strip=True)
            if not block_text:
                continue

            # Look for date patterns like "January 27, 2025" or "2025.01.27"
            date = self.normalize_date(block_text)
            if date and date.startswith(year):
                # Found a new meeting date
                if current_hearing:
                    hearings.append(current_hearing)
                current_hearing = self._make_hearing(
                    date=date,
                    title=f"PDAB Board Meeting - {block_text[:80]}",
                    url=page_url,
                )

            # Collect associated document links
            if current_hearing:
                for link in block.find_all("a", href=True):
                    href = link.get("href", "")
                    link_text = link.get_text(strip=True).lower()
                    full_url = urljoin(self.base_url, href)

                    if "agenda" in link_text or "agd" in href.lower():
                        current_hearing["agenda_url"] = full_url
                    elif "minutes" in link_text or "mins" in href.lower() or "min" in link_text:
                        current_hearing["minutes_url"] = full_url
                    elif "recording" in link_text or "video" in link_text or "youtube" in href:
                        current_hearing["recording_url"] = full_url
                    elif "slide" in link_text or "presentation" in link_text:
                        current_hearing["slides_url"] = full_url
                    elif "testimony" in link_text or "comment" in link_text:
                        current_hearing["testimony_url"] = full_url

            # Check for cancellation notices
            if current_hearing and "cancel" in block_text.lower():
                current_hearing["status"] = "canceled"

        if current_hearing:
            hearings.append(current_hearing)

        return hearings

    def _discover_documents(self) -> list[dict]:
        """Try to discover meeting documents using known URL patterns."""
        hearings = []
        # Maryland uses patterns like:
        #   /Documents/meetings/2024/pdab_agd_20240325.pdf  (agenda)
        #   /Documents/meetings/2025/CORRECTED 2025.01.27 Board Meeting Minutes.pdf
        # We can try to construct URLs for known patterns
        # This is a best-effort discovery for documents not linked from pages

        known_minutes_patterns = [
            ("/Documents/meetings/2025/CORRECTED%202025.01.27%20Board%20Meeting%20Minutes%20(2).pdf",
             "2025-01-27", "Board Meeting Minutes - January 27, 2025"),
            ("/Documents/meetings/2024/2024.05.20%20Meeting%20Minutes%20(2).pdf",
             "2024-05-20", "Board Meeting Minutes - May 20, 2024"),
            ("/documents/meetings/pdab_mins_20200113.pdf",
             "2020-01-13", "Board Meeting Minutes - January 13, 2020"),
        ]

        for path, date, title in known_minutes_patterns:
            url = urljoin(self.base_url, path)
            hearings.append(self._make_hearing(
                date=date,
                title=title,
                minutes_url=url,
                url=url,
            ))

        return hearings

    def _make_hearing(self, date: str, title: str, url: str = None, **kwargs) -> dict:
        hearing = {
            "state": self.state_code,
            "date": date,
            "title": title,
            "url": url or self.base_url,
            "hearing_type": "board_meeting",
            "status": "completed" if date < "2026-03-07" else "scheduled",
        }
        hearing.update(kwargs)
        return hearing
