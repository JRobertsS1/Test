"""State-specific PDAB scrapers."""
from pdab_scraper.scrapers.maryland import MarylandScraper
from pdab_scraper.scrapers.colorado import ColoradoScraper
from pdab_scraper.scrapers.oregon import OregonScraper

ALL_SCRAPERS = [MarylandScraper, ColoradoScraper, OregonScraper]
