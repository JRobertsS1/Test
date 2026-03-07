"""Scraper for Colorado Prescription Drug Affordability Board hearings."""

import logging
import re
from urllib.parse import urljoin

from pdab_scraper.scrapers.base import BaseScraper

logger = logging.getLogger(__name__)


class ColoradoScraper(BaseScraper):
    state_name = "Colorado"
    state_code = "CO"
    base_url = "https://doi.colorado.gov"
    pdab_url = "https://doi.colorado.gov/types-of-insurance/health-insurance/prescription-drug-affordability-review-board"

    # Known document URLs from the DOI site
    KNOWN_DOCUMENTS = [
        {
            "date": "2025-04-11",
            "title": "PDAB Board Meeting - April 11, 2025",
            "minutes_url": "https://doi.colorado.gov/sites/doi/files/documents/April%2011%20Minutes.pdf",
            "slides_url": "https://doi.colorado.gov/sites/doi/files/documents/April%2011%20Slides_0.pdf",
            "drugs": ["Enbrel", "Cosentyx", "Stelara"],
        },
        {
            "date": "2025-05-23",
            "title": "PDAB Board Meeting - May 23, 2025",
            "slides_url": "https://doi.colorado.gov/sites/doi/files/documents/May%2023%20PDAB%20Meeting%20Slides.pdf",
            "drugs": ["Enbrel", "Etanercept"],
        },
        {
            "date": "2025-07-11",
            "title": "PDAB Board Meeting - July 11, 2025",
            "slides_url": "https://doi.colorado.gov/sites/doi/files/documents/FINAL%20July%2011%20PDAB%20Meeting%20Slides_0.pdf",
            "drugs": ["Enbrel", "Etanercept"],
        },
        {
            "date": "2025-10-03",
            "title": "PDAB Board Meeting - October 3, 2025 (UPL Hearing)",
            "testimony_url": "https://doi.colorado.gov/sites/doi/files/documents/October%203%20UPL%20Written%20Testimonies.pdf",
            "hearing_type": "upl_hearing",
            "drugs": ["Enbrel"],
        },
        {
            "date": "2026-03-05",
            "title": "PDAB Board Meeting - March 5, 2026",
            "status": "scheduled",
        },
    ]

    def scrape_hearings(self) -> list[dict]:
        hearings = []

        # Scrape the main PDAB page
        page = self.fetch_page(self.pdab_url)
        if page:
            hearings.extend(self._parse_pdab_page(page))
            logger.info(f"CO: Parsed main PDAB page, found {len(hearings)} hearings")

        # Add known documents that may not be linked from the main page
        for doc in self.KNOWN_DOCUMENTS:
            hearing = {
                "state": self.state_code,
                "date": doc["date"],
                "title": doc["title"],
                "url": self.pdab_url,
                "hearing_type": doc.get("hearing_type", "board_meeting"),
                "status": doc.get("status", "completed"),
                "minutes_url": doc.get("minutes_url"),
                "slides_url": doc.get("slides_url"),
                "testimony_url": doc.get("testimony_url"),
                "drugs_discussed": ", ".join(doc["drugs"]) if "drugs" in doc else None,
            }
            hearings.append(hearing)

        # Try to discover additional meeting pages
        hearings.extend(self._discover_meetings())

        # Deduplicate
        seen = set()
        unique = []
        for h in hearings:
            key = (h["state"], h["date"], h["title"])
            if key not in seen:
                seen.add(key)
                unique.append(h)

        return unique

    def _parse_pdab_page(self, soup) -> list[dict]:
        """Parse the main PDAB page for meeting information."""
        hearings = []

        # Look for meeting-related content
        for link in soup.find_all("a", href=True):
            href = link.get("href", "")
            text = link.get_text(strip=True)
            full_url = urljoin(self.base_url, href)

            # Look for PDF documents (minutes, slides, testimony)
            if href.endswith(".pdf") and any(
                kw in text.lower() or kw in href.lower()
                for kw in ["minutes", "slides", "meeting", "testimony", "pdab"]
            ):
                date = self._extract_date_from_text(text) or self._extract_date_from_url(href)
                if date:
                    hearing = {
                        "state": self.state_code,
                        "date": date,
                        "title": f"PDAB Document - {text[:80]}",
                        "url": full_url,
                        "hearing_type": "board_meeting",
                        "status": "completed",
                    }
                    if "minutes" in text.lower():
                        hearing["minutes_url"] = full_url
                    elif "slide" in text.lower():
                        hearing["slides_url"] = full_url
                    elif "testimon" in text.lower():
                        hearing["testimony_url"] = full_url
                    hearings.append(hearing)

        # Look for upcoming meeting announcements
        for text_block in soup.find_all(["p", "div", "li"]):
            block_text = text_block.get_text(strip=True)
            if "next" in block_text.lower() and "meeting" in block_text.lower():
                date = self.normalize_date(block_text)
                if date:
                    hearings.append({
                        "state": self.state_code,
                        "date": date,
                        "title": f"PDAB Board Meeting - {block_text[:60]}",
                        "url": self.pdab_url,
                        "hearing_type": "board_meeting",
                        "status": "scheduled",
                    })

        return hearings

    def _discover_meetings(self) -> list[dict]:
        """Try to discover meetings from the announcements page."""
        hearings = []
        announcements_url = f"{self.base_url}/announcements"
        page = self.fetch_page(announcements_url)
        if not page:
            return hearings

        for link in page.find_all("a", href=True):
            text = link.get_text(strip=True)
            href = link.get("href", "")
            if "prescription drug affordability" in text.lower() or "pdab" in text.lower():
                full_url = urljoin(self.base_url, href)
                date = self.normalize_date(text)
                if date:
                    hearings.append({
                        "state": self.state_code,
                        "date": date,
                        "title": text[:100],
                        "url": full_url,
                        "hearing_type": "announcement",
                        "status": "completed",
                    })

        return hearings

    def _extract_date_from_text(self, text: str) -> str | None:
        """Extract date from text like 'April 11 Minutes'."""
        return self.normalize_date(text)

    def _extract_date_from_url(self, url: str) -> str | None:
        """Try to extract date from URL path."""
        # Pattern like "April%2011" or "May%2023"
        import re
        from datetime import datetime

        # URL-decoded month patterns
        month_pattern = r'(January|February|March|April|May|June|July|August|September|October|November|December)[\s%20]+(\d{1,2})'
        match = re.search(month_pattern, url, re.IGNORECASE)
        if match:
            month_str = match.group(1)
            day = match.group(2)
            # Guess year from context (most are 2025)
            for year in ["2025", "2024", "2026"]:
                try:
                    dt = datetime.strptime(f"{month_str} {day} {year}", "%B %d %Y")
                    return dt.strftime("%Y-%m-%d")
                except ValueError:
                    continue
        return None
