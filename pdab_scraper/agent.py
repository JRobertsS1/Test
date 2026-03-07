"""Core scraping agent that orchestrates continuous scraping and enrichment."""

import logging
import time
from datetime import datetime
from typing import Optional

import schedule

from pdab_scraper.database import HearingDatabase
from pdab_scraper.scrapers import ALL_SCRAPERS
from pdab_scraper.summarizer import summarize_hearing

logger = logging.getLogger(__name__)


class PDABAgent:
    """Agent that continuously scrapes, records, and enriches PDAB hearing data."""

    def __init__(self, db: Optional[HearingDatabase] = None, auto_summarize: bool = False):
        self.db = db or HearingDatabase()
        self.auto_summarize = auto_summarize
        self.scrapers = [cls() for cls in ALL_SCRAPERS]

    def scrape_all(self) -> dict:
        """Run all scrapers and store results. Returns stats."""
        stats = {"total_found": 0, "new": 0, "updated": 0, "errors": []}

        for scraper in self.scrapers:
            state = scraper.state_code
            logger.info(f"Scraping {scraper.state_name} PDAB hearings...")

            try:
                hearings = scraper.scrape_hearings()
                stats["total_found"] += len(hearings)

                new_count = 0
                for hearing in hearings:
                    # Try to enrich with document text
                    self._enrich_hearing(scraper, hearing)

                    hearing_id = self.db.upsert_hearing(hearing)
                    if hearing_id:
                        new_count += 1

                        # Store associated documents
                        for url_field, doc_type in [
                            ("agenda_url", "agenda"),
                            ("minutes_url", "minutes"),
                            ("slides_url", "slides"),
                            ("recording_url", "recording"),
                            ("testimony_url", "testimony"),
                        ]:
                            if hearing.get(url_field):
                                self.db.add_document(hearing_id, {
                                    "doc_type": doc_type,
                                    "title": f"{doc_type.title()} - {hearing['title']}",
                                    "url": hearing[url_field],
                                })

                stats["new"] += new_count
                self.db.log_scrape(state, len(hearings), new_count)
                logger.info(f"  {scraper.state_name}: {len(hearings)} found, {new_count} stored/updated")

            except Exception as e:
                error_msg = f"{scraper.state_name}: {e}"
                stats["errors"].append(error_msg)
                self.db.log_scrape(state, 0, 0, str(e))
                logger.error(f"  Error scraping {scraper.state_name}: {e}")

        if self.auto_summarize:
            self._summarize_unsummarized()

        return stats

    def scrape_state(self, state_code: str) -> dict:
        """Scrape a single state."""
        for scraper in self.scrapers:
            if scraper.state_code == state_code.upper():
                hearings = scraper.scrape_hearings()
                new_count = 0
                for hearing in hearings:
                    self._enrich_hearing(scraper, hearing)
                    hearing_id = self.db.upsert_hearing(hearing)
                    if hearing_id:
                        new_count += 1
                self.db.log_scrape(state_code.upper(), len(hearings), new_count)
                return {"found": len(hearings), "new": new_count}
        raise ValueError(f"Unknown state code: {state_code}. Available: MD, CO, OR")

    def _enrich_hearing(self, scraper, hearing: dict):
        """Try to fetch and extract text from hearing documents."""
        # Try to get agenda text
        if hearing.get("agenda_url") and not hearing.get("agenda_text"):
            text = scraper.fetch_pdf_text(hearing["agenda_url"])
            if text:
                hearing["agenda_text"] = text
                # Extract drug names
                drugs = scraper.extract_drugs_from_text(text)
                if drugs and not hearing.get("drugs_discussed"):
                    hearing["drugs_discussed"] = ", ".join(drugs)

        # Try to get minutes text
        if hearing.get("minutes_url") and not hearing.get("minutes_text"):
            text = scraper.fetch_pdf_text(hearing["minutes_url"])
            if text:
                hearing["minutes_text"] = text
                drugs = scraper.extract_drugs_from_text(text)
                if drugs:
                    existing = set((hearing.get("drugs_discussed") or "").split(", "))
                    existing.discard("")
                    existing.update(drugs)
                    hearing["drugs_discussed"] = ", ".join(sorted(existing))

    def _summarize_unsummarized(self):
        """Use Claude to summarize hearings that don't have summaries yet."""
        hearings = self.db.conn.execute(
            "SELECT * FROM hearings WHERE summary IS NULL AND (agenda_text IS NOT NULL OR minutes_text IS NOT NULL) LIMIT 10"
        ).fetchall()

        for row in hearings:
            hearing = dict(row)
            try:
                docs = self.db.get_documents(hearing["id"])
                result = summarize_hearing(hearing, docs)
                self.db.conn.execute(
                    """UPDATE hearings SET
                        summary = ?, drugs_discussed = COALESCE(?, drugs_discussed),
                        key_decisions = ?, public_comments_summary = ?,
                        updated_at = datetime('now')
                       WHERE id = ?""",
                    (result["summary"], result["drugs_discussed"],
                     result["key_decisions"], result["public_comments_summary"],
                     hearing["id"]),
                )
                self.db.conn.commit()
                logger.info(f"Summarized: {hearing['title']}")
            except Exception as e:
                logger.warning(f"Failed to summarize hearing {hearing['id']}: {e}")

    def run_continuous(self, interval_hours: int = 6):
        """Run the scraper continuously on a schedule."""
        logger.info(f"Starting continuous scraping every {interval_hours} hours")
        logger.info("Press Ctrl+C to stop")

        # Run immediately on start
        self.scrape_all()

        # Schedule recurring runs
        schedule.every(interval_hours).hours.do(self.scrape_all)

        try:
            while True:
                schedule.run_pending()
                time.sleep(60)
        except KeyboardInterrupt:
            logger.info("Stopping continuous scraper")
