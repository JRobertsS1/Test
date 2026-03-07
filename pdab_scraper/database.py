"""SQLite database with full-text search for PDAB hearing records."""

import sqlite3
import json
from datetime import datetime
from pathlib import Path
from typing import Optional


DEFAULT_DB_PATH = Path.home() / ".pdab_scraper" / "hearings.db"


class HearingDatabase:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS hearings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                state TEXT NOT NULL,
                date TEXT NOT NULL,
                title TEXT NOT NULL,
                hearing_type TEXT DEFAULT 'board_meeting',
                status TEXT DEFAULT 'scheduled',
                url TEXT,
                agenda_url TEXT,
                minutes_url TEXT,
                recording_url TEXT,
                slides_url TEXT,
                testimony_url TEXT,
                agenda_text TEXT,
                minutes_text TEXT,
                summary TEXT,
                drugs_discussed TEXT,
                key_decisions TEXT,
                public_comments_summary TEXT,
                raw_html TEXT,
                metadata TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                UNIQUE(state, date, title)
            );

            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hearing_id INTEGER REFERENCES hearings(id),
                doc_type TEXT NOT NULL,
                title TEXT,
                url TEXT NOT NULL,
                local_path TEXT,
                content_text TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(hearing_id, url)
            );

            CREATE TABLE IF NOT EXISTS scrape_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                state TEXT NOT NULL,
                scraped_at TEXT DEFAULT (datetime('now')),
                hearings_found INTEGER DEFAULT 0,
                new_hearings INTEGER DEFAULT 0,
                errors TEXT
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS hearings_fts USING fts5(
                state, date, title, hearing_type,
                agenda_text, minutes_text, summary,
                drugs_discussed, key_decisions,
                public_comments_summary,
                content='hearings',
                content_rowid='id'
            );

            CREATE TRIGGER IF NOT EXISTS hearings_ai AFTER INSERT ON hearings BEGIN
                INSERT INTO hearings_fts(
                    rowid, state, date, title, hearing_type,
                    agenda_text, minutes_text, summary,
                    drugs_discussed, key_decisions, public_comments_summary
                ) VALUES (
                    new.id, new.state, new.date, new.title, new.hearing_type,
                    new.agenda_text, new.minutes_text, new.summary,
                    new.drugs_discussed, new.key_decisions, new.public_comments_summary
                );
            END;

            CREATE TRIGGER IF NOT EXISTS hearings_au AFTER UPDATE ON hearings BEGIN
                INSERT INTO hearings_fts(
                    hearings_fts, rowid, state, date, title, hearing_type,
                    agenda_text, minutes_text, summary,
                    drugs_discussed, key_decisions, public_comments_summary
                ) VALUES (
                    'delete', old.id, old.state, old.date, old.title, old.hearing_type,
                    old.agenda_text, old.minutes_text, old.summary,
                    old.drugs_discussed, old.key_decisions, old.public_comments_summary
                );
                INSERT INTO hearings_fts(
                    rowid, state, date, title, hearing_type,
                    agenda_text, minutes_text, summary,
                    drugs_discussed, key_decisions, public_comments_summary
                ) VALUES (
                    new.id, new.state, new.date, new.title, new.hearing_type,
                    new.agenda_text, new.minutes_text, new.summary,
                    new.drugs_discussed, new.key_decisions, new.public_comments_summary
                );
            END;
        """)
        self.conn.commit()

    def upsert_hearing(self, hearing: dict) -> int:
        """Insert or update a hearing record. Returns the hearing id."""
        existing = self.conn.execute(
            "SELECT id FROM hearings WHERE state = ? AND date = ? AND title = ?",
            (hearing["state"], hearing["date"], hearing["title"]),
        ).fetchone()

        if existing:
            hearing_id = existing["id"]
            sets = []
            vals = []
            for key in [
                "hearing_type", "status", "url", "agenda_url", "minutes_url",
                "recording_url", "slides_url", "testimony_url", "agenda_text",
                "minutes_text", "summary", "drugs_discussed", "key_decisions",
                "public_comments_summary", "raw_html", "metadata",
            ]:
                if key in hearing and hearing[key] is not None:
                    sets.append(f"{key} = ?")
                    vals.append(hearing[key])
            if sets:
                sets.append("updated_at = datetime('now')")
                vals.append(hearing_id)
                self.conn.execute(
                    f"UPDATE hearings SET {', '.join(sets)} WHERE id = ?", vals
                )
                self.conn.commit()
            return hearing_id

        cols = [k for k in hearing if hearing[k] is not None]
        placeholders = ", ".join("?" for _ in cols)
        vals = [hearing[k] for k in cols]
        cur = self.conn.execute(
            f"INSERT INTO hearings ({', '.join(cols)}) VALUES ({placeholders})", vals
        )
        self.conn.commit()
        return cur.lastrowid

    def add_document(self, hearing_id: int, doc: dict):
        """Add a document linked to a hearing."""
        try:
            self.conn.execute(
                """INSERT OR IGNORE INTO documents (hearing_id, doc_type, title, url, local_path, content_text)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (hearing_id, doc.get("doc_type", "other"), doc.get("title"),
                 doc["url"], doc.get("local_path"), doc.get("content_text")),
            )
            self.conn.commit()
        except sqlite3.IntegrityError:
            pass

    def log_scrape(self, state: str, hearings_found: int, new_hearings: int, errors: str = None):
        self.conn.execute(
            "INSERT INTO scrape_log (state, hearings_found, new_hearings, errors) VALUES (?, ?, ?, ?)",
            (state, hearings_found, new_hearings, errors),
        )
        self.conn.commit()

    def search(self, query: str, state: str = None, limit: int = 50) -> list[dict]:
        """Full-text search across all hearing records."""
        sql = """
            SELECT h.*, rank
            FROM hearings_fts fts
            JOIN hearings h ON h.id = fts.rowid
            WHERE hearings_fts MATCH ?
        """
        params = [query]
        if state:
            sql += " AND h.state = ?"
            params.append(state)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_hearings(self, state: str = None, limit: int = 100,
                     year: int = None, drug: str = None) -> list[dict]:
        """Get hearings with optional filters."""
        sql = "SELECT * FROM hearings WHERE 1=1"
        params = []
        if state:
            sql += " AND state = ?"
            params.append(state)
        if year:
            sql += " AND date LIKE ?"
            params.append(f"{year}%")
        if drug:
            sql += " AND (drugs_discussed LIKE ? OR agenda_text LIKE ? OR minutes_text LIKE ?)"
            params.extend([f"%{drug}%"] * 3)
        sql += " ORDER BY date DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_hearing(self, hearing_id: int) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM hearings WHERE id = ?", (hearing_id,)).fetchone()
        return dict(row) if row else None

    def get_documents(self, hearing_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM documents WHERE hearing_id = ?", (hearing_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> dict:
        stats = {}
        stats["total_hearings"] = self.conn.execute("SELECT COUNT(*) FROM hearings").fetchone()[0]
        stats["total_documents"] = self.conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        rows = self.conn.execute(
            "SELECT state, COUNT(*) as count FROM hearings GROUP BY state"
        ).fetchall()
        stats["by_state"] = {r["state"]: r["count"] for r in rows}
        last = self.conn.execute(
            "SELECT state, MAX(scraped_at) as last FROM scrape_log GROUP BY state"
        ).fetchall()
        stats["last_scraped"] = {r["state"]: r["last"] for r in last}
        return stats

    def close(self):
        self.conn.close()
