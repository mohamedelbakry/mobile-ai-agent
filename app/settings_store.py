"""A tiny key/value table on the app's own database.

The Gmail refresh token is the one secret that cannot live in the host's
environment: a person produces it by tapping a consent screen while the
service is already running, and a free host gives no shell to set it from.
So it is kept here, beside everything else, and the config falls back to it
when GMAIL_REFRESH_TOKEN is empty.
"""

from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""


class SettingsStore:
    """Small enough to stay obvious: read one key, write one key."""

    def __init__(self, db) -> None:
        self._db = db
        self._db.executescript(SCHEMA)

    def get(self, key: str) -> str:
        row = self._db.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return str(row["value"]) if row else ""

    def set(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
