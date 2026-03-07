"""Base scraper class for PDAB hearing scrapers."""

import logging
import re
import time
from abc import ABC, abstractmethod
from io import BytesIO
from typing import Optional

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

# Common user agent to avoid blocks
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


class BaseScraper(ABC):
    """Base class for all state PDAB scrapers."""

    state_name: str = ""
    state_code: str = ""
    base_url: str = ""

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    @abstractmethod
    def scrape_hearings(self) -> list[dict]:
        """Scrape all available hearings. Returns list of hearing dicts."""
        ...

    def fetch_page(self, url: str, retries: int = 3) -> Optional[BeautifulSoup]:
        """Fetch a page and return parsed BeautifulSoup."""
        for attempt in range(retries):
            try:
                resp = self.session.get(url, timeout=30)
                resp.raise_for_status()
                return BeautifulSoup(resp.text, "lxml")
            except requests.RequestException as e:
                logger.warning(f"Attempt {attempt + 1} failed for {url}: {e}")
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
        return None

    def fetch_text(self, url: str) -> Optional[str]:
        """Fetch raw text content from a URL."""
        try:
            resp = self.session.get(url, timeout=30)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as e:
            logger.warning(f"Failed to fetch {url}: {e}")
            return None

    def fetch_pdf_text(self, url: str) -> Optional[str]:
        """Fetch a PDF and extract text. Returns None if extraction fails."""
        try:
            resp = self.session.get(url, timeout=60)
            resp.raise_for_status()
            # Try to extract text from PDF using basic heuristics
            # For production, you'd use pdfplumber or PyPDF2
            content = resp.content
            # Simple text extraction from PDF streams
            text_parts = []
            # Extract text between BT and ET markers (PDF text objects)
            raw = content.decode("latin-1", errors="ignore")
            for match in re.finditer(r'\(([^)]+)\)', raw):
                text = match.group(1)
                if len(text) > 2 and any(c.isalpha() for c in text):
                    text_parts.append(text)
            if text_parts:
                return "\n".join(text_parts)
            return f"[PDF content from {url} - install pdfplumber for full text extraction]"
        except requests.RequestException as e:
            logger.warning(f"Failed to fetch PDF {url}: {e}")
            return None

    def normalize_date(self, date_str: str) -> Optional[str]:
        """Try to parse various date formats into YYYY-MM-DD."""
        import re
        from datetime import datetime

        date_str = date_str.strip()

        patterns = [
            (r"(\d{4})-(\d{2})-(\d{2})", "%Y-%m-%d"),
            (r"(\d{4})\.(\d{2})\.(\d{2})", "%Y.%m.%d"),
            (r"(\d{1,2})/(\d{1,2})/(\d{4})", "%m/%d/%Y"),
            (r"(\w+ \d{1,2},? \d{4})", None),
        ]

        for pattern, fmt in patterns:
            match = re.search(pattern, date_str)
            if match:
                try:
                    if fmt:
                        dt = datetime.strptime(match.group(0), fmt)
                    else:
                        # Try common textual formats
                        for f in ["%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y"]:
                            try:
                                dt = datetime.strptime(match.group(0), f)
                                break
                            except ValueError:
                                continue
                        else:
                            continue
                    return dt.strftime("%Y-%m-%d")
                except ValueError:
                    continue
        return None

    def extract_drugs_from_text(self, text: str) -> list[str]:
        """Extract likely drug names from text using common PDAB-reviewed drugs."""
        known_drugs = [
            "Ozempic", "Trulicity", "Jardiance", "Farxiga", "Dupixent",
            "Skyrizi", "Humira", "Enbrel", "Cosentyx", "Stelara",
            "Xtandi", "Cabometyx", "Vraylar", "Wegovy", "Mounjaro",
            "Keytruda", "Revlimid", "Eliquis", "Xarelto", "Rinvoq",
            "Otezla", "Tremfya", "Taltz", "Entyvio", "Ocrevus",
            "Gilenya", "Tecfidera", "Aubagio", "Trikafta", "Imbruvica",
            "Ibrance", "Tagrisso", "Lynparza", "Calquence", "Pomalyst",
            "Darzalex", "Opdivo", "Yervoy", "Rituxan", "Avastin",
            "Herceptin", "Perjeta", "Kadcyla", "Etanercept",
        ]
        if not text:
            return []
        found = []
        text_lower = text.lower()
        for drug in known_drugs:
            if drug.lower() in text_lower:
                found.append(drug)
        return found
