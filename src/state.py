import json
import os
import threading
from datetime import datetime, timezone

_LOCK = threading.Lock()


class State:
    """Tracks which content items have been processed and today's spend,
    persisted to a JSON file so restarts don't reprocess old content or
    reset risk limits.
    """

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._data = self._load()

    def _load(self) -> dict:
        if os.path.exists(self.path):
            with open(self.path, "r") as f:
                return json.load(f)
        return {"seen_urls": [], "daily_spend_usd": 0.0, "daily_spend_date": None}

    def _save(self):
        with open(self.path, "w") as f:
            json.dump(self._data, f, indent=2)

    def is_seen(self, url: str) -> bool:
        with _LOCK:
            return url in self._data["seen_urls"]

    def mark_seen(self, url: str):
        with _LOCK:
            self._data["seen_urls"].append(url)
            # Keep the seen list from growing unbounded.
            self._data["seen_urls"] = self._data["seen_urls"][-2000:]
            self._save()

    def _roll_daily_spend_if_needed(self):
        today = datetime.now(timezone.utc).date().isoformat()
        if self._data.get("daily_spend_date") != today:
            self._data["daily_spend_date"] = today
            self._data["daily_spend_usd"] = 0.0

    def daily_spend_usd(self) -> float:
        with _LOCK:
            self._roll_daily_spend_if_needed()
            return self._data["daily_spend_usd"]

    def add_spend(self, amount_usd: float):
        with _LOCK:
            self._roll_daily_spend_if_needed()
            self._data["daily_spend_usd"] += amount_usd
            self._save()
