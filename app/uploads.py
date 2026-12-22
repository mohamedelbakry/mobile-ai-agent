"""Uploads that survive a restart.

The free host has no persistent disk: a file he sends is gone the moment the
container restarts, and a redeploy is a restart. That is not a detail - he sends
a photo and asks about it later, and "the file is gone" is a broken product.

So every upload is also written into the same hosted database as his memory, as
base64 text, and put back on disk the moment something asks for it again. Bounded
on purpose: a per-file cap and a small number of files kept, because a database
is not a disk and the free tier is small.
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

MAX_FILE_BYTES = 4_000_000
KEEP_FILES = 40

SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    path        TEXT NOT NULL UNIQUE,
    mime        TEXT,
    size        INTEGER,
    content     TEXT,
    created_at  TEXT NOT NULL
);
"""


class UploadError(Exception):
    pass


class UploadStore:
    def __init__(self, db, max_bytes: int = MAX_FILE_BYTES, keep: int = KEEP_FILES) -> None:
        self.db = db
        self.max_bytes = int(max_bytes)
        self.keep = max(1, int(keep))
        self.db.executescript(SCHEMA)

    def save(self, path, name: str = "", mime: str = "") -> dict:
        target = Path(str(path))
        if not target.is_file():
            raise UploadError(f"no such file: {path}")
        size = target.stat().st_size
        if size > self.max_bytes:
            return {
                "stored": False,
                "reason": f"too big to keep ({size} bytes, cap {self.max_bytes})",
            }
        payload = base64.b64encode(target.read_bytes()).decode("ascii")
        self.db.execute(
            "INSERT OR REPLACE INTO uploads (name, path, mime, size, content, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name or target.name, str(target), mime or "", size, payload, str(int(time.time()))),
        )
        self.db.execute(
            "DELETE FROM uploads WHERE id NOT IN "
            "(SELECT id FROM uploads ORDER BY id DESC LIMIT ?)",
            (self.keep,),
        )
        self.db.commit()
        return {"stored": True, "size": size}

    def restore(self, path) -> bool:
        """Put a file back on disk from the database. True when it was restored."""
        target = Path(str(path))
        if target.is_file():
            return False
        row = self.db.execute(
            "SELECT content FROM uploads WHERE path = ?", (str(target),)
        ).fetchone()
        if not row or not row.get("content"):
            return False
        try:
            data = base64.b64decode(row["content"])
        except Exception as exc:  # noqa: BLE001
            raise UploadError(f"the stored copy is unreadable: {type(exc).__name__}") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return True

    def kept(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT name, path, size, created_at FROM uploads ORDER BY id DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def add_upload_tools(tools, uploads: UploadStore) -> None:
    """Register kept_files, so he can see what survived."""
    from .tools import Tool, _obj

    def kept_files():
        rows = uploads.kept()
        if not rows:
            return "no uploads are kept yet"
        lines = [f"{len(rows)} uploads kept (they survive a restart):"]
        for row in rows:
            lines.append(f"- {row['name']} ({row['size']} bytes) at {row['path']}")
        return "\n".join(lines)

    tools.add(
        Tool(
            "kept_files",
            "List the files the owner uploaded that are still kept, with their paths. "
            "Uploads survive a restart, so a file from earlier can still be used.",
            _obj({}, []),
            kept_files,
        )
    )
