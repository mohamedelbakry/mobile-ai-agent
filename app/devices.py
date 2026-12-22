"""Who is allowed in, without a reusable secret in a URL or an app.

The web chat used to trust one long key. A key that lives in a URL, an APK or a
message is a key that leaks, and once it leaks it opens the whole agent: shell,
mail, files. So access is per device:

1. He opens the page with no cookie and asks for a code. The server makes a
   six-digit code that lives ten minutes and belongs to one enrollment.
2. He sends the code to me. It is approved once, on the host, by a person who
   knows it was his: `python -m app --approve-code 123456`.
3. Approval mints a device token: 32 random bytes, stored only as a SHA-256
   hash. The page collects it exactly once and keeps it in an HttpOnly cookie.
4. The device can be listed and revoked by id. Nothing reusable is ever written
   into a page, a link or an app.

The master WEB_CHAT_TOKEN stays for the owner's own scripts, and rotating it
kills nothing else.
"""

from __future__ import annotations

import hashlib
import secrets
import time

CODE_TTL_SECONDS = 600
SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    label       TEXT NOT NULL,
    token_hash  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    last_seen   TEXT,
    revoked     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS enrollments (
    id          TEXT PRIMARY KEY,
    code        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    device_id   INTEGER,
    token_once  TEXT
);
"""


def _hash(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


class DeviceStore:
    """Enrollments and enrolled devices, in the same database as the memory."""

    def __init__(self, db) -> None:
        self.db = db
        self.db.executescript(SCHEMA)

    # -------------------------------------------------------------- enrolling
    def start(self) -> dict:
        """A fresh code for one device that is waiting to be let in."""
        now = int(time.time())
        ident = secrets.token_hex(8)
        code = f"{secrets.randbelow(1_000_000):06d}"
        self.db.execute(
            "INSERT INTO enrollments (id, code, created_at, expires_at, status) "
            "VALUES (?, ?, ?, ?, 'pending')",
            (ident, code, str(now), str(now + CODE_TTL_SECONDS)),
        )
        self.db.commit()
        return {"id": ident, "code": code, "expires_in": CODE_TTL_SECONDS}

    def status(self, ident: str) -> dict:
        row = self.db.execute(
            "SELECT * FROM enrollments WHERE id = ?", (ident,)
        ).fetchone()
        if not row:
            return {"status": "unknown"}
        if row["status"] == "pending" and int(row["expires_at"]) < int(time.time()):
            return {"status": "expired"}
        return {"status": row["status"]}

    def approve(self, code: str, label: str = "phone") -> dict:
        """Approve one waiting code. Returns the new device, or why it did not."""
        code = (code or "").strip()
        if not code:
            return {"ok": False, "error": "no code given"}
        rows = self.db.execute(
            "SELECT * FROM enrollments WHERE code = ? AND status = 'pending'", (code,)
        ).fetchall()
        now = int(time.time())
        live = [row for row in rows if int(row["expires_at"]) >= now]
        if not live:
            return {"ok": False, "error": "no waiting enrollment with that code"}
        row = live[-1]
        token = secrets.token_urlsafe(32)
        self.db.execute(
            "INSERT INTO devices (label, token_hash, created_at) VALUES (?, ?, ?)",
            (label or "phone", _hash(token), str(now)),
        )
        device = self.db.execute(
            "SELECT id FROM devices WHERE token_hash = ?", (_hash(token),)
        ).fetchone()
        self.db.execute(
            "UPDATE enrollments SET status = 'approved', device_id = ?, token_once = ?, "
            "code = '' WHERE id = ?",
            (device["id"] if device else None, token, row["id"]),
        )
        self.db.commit()
        return {"ok": True, "device_id": device["id"] if device else None}

    def collect(self, ident: str) -> dict:
        """Hand the approved device its token, once."""
        row = self.db.execute(
            "SELECT * FROM enrollments WHERE id = ?", (ident,)
        ).fetchone()
        if not row:
            return {"status": "unknown"}
        if row["status"] == "approved" and row["token_once"]:
            token = row["token_once"]
            self.db.execute(
                "UPDATE enrollments SET status = 'claimed', token_once = '' WHERE id = ?",
                (ident,),
            )
            self.db.commit()
            return {"status": "approved", "token": token}
        if row["status"] == "pending" and int(row["expires_at"]) < int(time.time()):
            return {"status": "expired"}
        return {"status": row["status"]}

    # ---------------------------------------------------------------- devices
    def check(self, token: str) -> bool:
        """True for a live enrolled device. Touches last_seen at most hourly."""
        if not token:
            return False
        row = self.db.execute(
            "SELECT id, revoked, last_seen FROM devices WHERE token_hash = ?",
            (_hash(token),),
        ).fetchone()
        if not row or row["revoked"]:
            return False
        now = int(time.time())
        try:
            stale = not row["last_seen"] or now - int(row["last_seen"]) > 3600
        except (TypeError, ValueError):
            stale = True
        if stale:
            try:
                self.db.execute(
                    "UPDATE devices SET last_seen = ? WHERE id = ?", (str(now), row["id"])
                )
                self.db.commit()
            except Exception:  # a failed touch must never block a request
                pass
        return True

    def devices(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, label, created_at, last_seen, revoked FROM devices ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]

    def revoke(self, device_id) -> dict:
        try:
            ident = int(str(device_id).strip())
        except (TypeError, ValueError):
            return {"ok": False, "error": "device id must be a number"}
        row = self.db.execute("SELECT id FROM devices WHERE id = ?", (ident,)).fetchone()
        if not row:
            return {"ok": False, "error": f"no device {ident}"}
        self.db.execute("UPDATE devices SET revoked = 1 WHERE id = ?", (ident,))
        self.db.commit()
        return {"ok": True, "device_id": ident}
