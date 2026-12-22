"""Persistent memory: short facts the agent keeps between conversations.

One SQLite file in the data directory, so it survives a restart as long as the
data directory does. Deliberately small: a fact is a sentence, search is a
word match over those sentences, and only a handful of facts are ever put in
front of the model. Memory must not fill the context window.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path

from .store import SQLiteDB

# How much remembered text may go into the prompt at the start of a chat.
MAX_CONTEXT_CHARS = 1200

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    text       TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS facts_text ON facts (text);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Memory:
    """Add, search and forget facts. Safe to call from more than one thread."""

    def __init__(self, db) -> None:
        """`db` is a path (a local file) or an open store from app.store."""
        self._lock = threading.RLock()  # forget() searches while holding it
        if hasattr(db, "execute"):
            self._db = db
            self.path = getattr(db, "path", None)
        else:
            self.path = Path(db)
            self._db = SQLiteDB(self.path)
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    # ---------------------------------------------------------------- writing
    def add(self, text: str, tags: str = "") -> dict:
        text = (text or "").strip()
        if not text:
            raise ValueError("empty fact")
        text = text[:1000]
        tags = " ".join((tags or "").replace(",", " ").split())[:200]
        stamp = _now()
        with self._lock:
            self._db.execute(
                """
                INSERT INTO facts (text, tags, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(text) DO UPDATE SET
                    tags = excluded.tags, updated_at = excluded.updated_at
                """,
                (text, tags, stamp, stamp),
            )
            self._db.commit()
            row = self._db.execute("SELECT * FROM facts WHERE text = ?", (text,)).fetchone()
        return dict(row)

    def forget(self, fact_id: int | None = None, query: str = "") -> int:
        """Delete one fact by id, or every fact matching a query. Returns a count."""
        with self._lock:
            if fact_id is not None:
                cur = self._db.execute("DELETE FROM facts WHERE id = ?", (int(fact_id),))
            elif (query or "").strip():
                ids = [row["id"] for row in self._search_rows(query, limit=50)]
                if not ids:
                    return 0
                marks = ",".join("?" for _ in ids)
                cur = self._db.execute(f"DELETE FROM facts WHERE id IN ({marks})", ids)
            else:
                return 0
            self._db.commit()
            return cur.rowcount or 0

    # ---------------------------------------------------------------- reading
    @staticmethod
    def _terms(query: str) -> list[str]:
        words = [w.strip() for w in (query or "").replace(",", " ").split()]
        return [w for w in words if len(w) >= 2][:8]

    def _search_rows(self, query: str, limit: int = 5) -> list[dict]:
        terms = self._terms(query)
        if not terms:
            return []
        where = " OR ".join("text LIKE ?" for _ in terms)
        params = [f"%{t}%" for t in terms]
        with self._lock:
            return list(
                self._db.execute(
                    f"SELECT * FROM facts WHERE {where} ORDER BY updated_at DESC LIMIT ?",
                    params + [max(1, int(limit))],
                )
            )

    def search(self, query: str, limit: int = 5) -> list[dict]:
        return [dict(row) for row in self._search_rows(query, limit)]

    def recent(self, limit: int = 8) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM facts ORDER BY updated_at DESC LIMIT ?", (max(1, int(limit)),)
            )
            return [dict(row) for row in rows]

    def count(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) AS n FROM facts").fetchone()
            return int(row["n"] if row else 0)

    # ---------------------------------------------------------------- prompting
    def context_for(self, text: str, limit: int = 8) -> str:
        """A short block of facts worth having in mind for this message.

        Facts matching the message come first, then the most recent ones, with
        a hard character cap so a big memory never crowds out the conversation.
        """
        picked: list[dict] = []
        seen: set[int] = set()
        for fact in self.search(text, limit=limit) + self.recent(limit=4):
            if fact["id"] in seen:
                continue
            seen.add(fact["id"])
            picked.append(fact)
        if not picked:
            return ""
        lines: list[str] = []
        used = 0
        for fact in picked:
            line = f"- #{fact['id']} {fact['text']}"
            if fact["tags"]:
                line += f" (tags: {fact['tags']})"
            if used + len(line) + 1 > MAX_CONTEXT_CHARS:
                break
            lines.append(line)
            used += len(line) + 1
        if not lines:
            return ""
        return (
            "What you already know from earlier conversations, from your memory file.\n"
            "Use it when it is relevant; do not recite it.\n" + "\n".join(lines)
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()


def add_memory_tools(tools, memory: "Memory") -> None:
    """Register remember / recall / forget on a Tools registry."""
    from .tools import Tool, _obj

    def remember(text: str, tags: str = "") -> str:
        fact = memory.add(text, tags)
        return f"saved fact #{fact['id']}"

    def recall(query: str = "", limit: int = 5) -> str:
        rows = memory.search(query, limit) if query.strip() else memory.recent(limit)
        if not rows:
            return "nothing remembered about that"
        return "\n".join(
            f"#{row['id']} {row['text']}" + (f" (tags: {row['tags']})" if row["tags"] else "")
            for row in rows
        )

    def forget(fact_id: int = 0, query: str = "") -> str:
        removed = memory.forget(fact_id or None, query)
        return f"forgot {removed} fact(s)" if removed else "nothing matched, nothing removed"

    tools.add(
        Tool(
            "remember",
            "Save one short fact about the owner so it is still there in the next "
            "conversation. One sentence per fact. Use it for preferences, decisions, "
            "names, ongoing work, anything worth not asking again.",
            _obj(
                {
                    "text": {"type": "string", "description": "The fact, one sentence"},
                    "tags": {"type": "string", "description": "Optional words to find it by"},
                },
                ["text"],
            ),
            remember,
        )
    )
    tools.add(
        Tool(
            "recall",
            "Search your memory of the owner. Empty query returns the most recent facts.",
            _obj(
                {
                    "query": {"type": "string", "description": "Words to look for"},
                    "limit": {"type": "integer", "description": "How many (default 5)"},
                },
                [],
            ),
            recall,
        )
    )
    tools.add(
        Tool(
            "forget",
            "Delete a fact from memory by its id, or every fact matching a query. "
            "Use it when the owner says something is wrong or no longer true.",
            _obj(
                {
                    "fact_id": {"type": "integer", "description": "Fact id to delete"},
                    "query": {"type": "string", "description": "Or delete every fact matching this"},
                },
                [],
            ),
            forget,
        )
    )
