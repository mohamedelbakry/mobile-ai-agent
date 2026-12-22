"""Where the memory and the schedule live.

Two backends behind one small interface:

- SQLiteDB: a file. Free, instant, and the default. On a host with an ephemeral
  disk it survives a restart of the process but not a redeploy.
- TursoDB: a hosted libSQL database spoken to over HTTPS. Same SQL, no driver,
  no build step, and the data is not on the container, so a redeploy does not
  lose it.

The interface is deliberately tiny - executescript, execute, commit, close -
because that is all the memory and the schedule store use.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import requests

TIMEOUT = 20


class Result:
    """Just enough of a DB-API cursor for the stores to work with."""

    def __init__(self, rows: list[dict], rowcount: int = 0, lastrowid: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict]:
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class SQLiteDB:
    """A local SQLite file."""

    kind = "sqlite"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row

    def executescript(self, sql: str) -> None:
        self._db.executescript(sql)
        self._db.commit()

    def execute(self, sql: str, params: tuple | list = ()) -> Result:
        cur = self._db.execute(sql, tuple(params))
        rows = [dict(row) for row in cur.fetchall()] if cur.description else []
        return Result(rows, cur.rowcount or 0, cur.lastrowid or 0)

    def commit(self) -> None:
        self._db.commit()

    def close(self) -> None:
        self._db.close()


def _arg(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "real", "value": str(value)}
    return {"type": "text", "value": str(value)}


def _cell(value):
    if not isinstance(value, dict):
        return value
    kind = value.get("type")
    if kind == "null":
        return None
    raw = value.get("value")
    if kind == "integer":
        try:
            return int(raw)
        except (TypeError, ValueError):
            return raw
    if kind == "real":
        try:
            return float(raw)
        except (TypeError, ValueError):
            return raw
    return raw


class TursoError(RuntimeError):
    pass


class TursoDB:
    """A hosted libSQL database, spoken to over its HTTPS pipeline API."""

    kind = "turso"

    def __init__(self, url: str, token: str, timeout: int = TIMEOUT) -> None:
        self.url = (url or "").strip().rstrip("/")
        # Turso hands out libsql://host; the HTTP pipeline is https://host.
        if self.url.startswith("libsql://"):
            self.url = "https://" + self.url[len("libsql://") :]
        elif self.url and not self.url.startswith("http"):
            self.url = f"https://{self.url}"
        if self.url.endswith("/v2/pipeline"):
            self.endpoint = self.url
        else:
            self.endpoint = f"{self.url}/v2/pipeline"
        self.token = (token or "").strip()
        self.timeout = timeout

    def _pipeline(self, statements: list[tuple[str, tuple]]) -> list[dict]:
        requests_body = [
            {"type": "execute", "stmt": {"sql": sql, "args": [_arg(v) for v in params]}}
            for sql, params in statements
        ]
        requests_body.append({"type": "close"})
        try:
            reply = requests.post(
                self.endpoint,
                json={"requests": requests_body},
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise TursoError(f"network error: {type(exc).__name__}") from exc
        if reply.status_code >= 400:
            raise TursoError(f"turso returned {reply.status_code}: {reply.text[:200]}")
        try:
            payload = reply.json()
        except ValueError as exc:
            raise TursoError("turso returned something that was not JSON") from exc
        out = []
        for item in payload.get("results") or []:
            if item.get("type") == "error":
                raise TursoError(str(item.get("error") or "turso error")[:200])
            out.append((item.get("response") or {}).get("result") or {})
        return out

    def executescript(self, sql: str) -> None:
        statements = [(part.strip(), ()) for part in sql.split(";") if part.strip()]
        if statements:
            self._pipeline(statements)

    def execute(self, sql: str, params: tuple | list = ()) -> Result:
        result = self._pipeline([(sql, tuple(params))])[0]
        cols = [col.get("name") for col in result.get("cols") or []]
        rows = [
            {name: _cell(cell) for name, cell in zip(cols, row)}
            for row in result.get("rows") or []
        ]
        last = result.get("last_insert_rowid")
        try:
            last_id = int(last) if last is not None else 0
        except (TypeError, ValueError):
            last_id = 0
        return Result(rows, int(result.get("affected_row_count") or 0), last_id)

    def commit(self) -> None:  # each statement is already its own transaction
        return None

    def close(self) -> None:
        return None


def open_db(path: str | Path | None = None, url: str = "", token: str = ""):
    """Turso when it is configured, a local file otherwise."""
    if (url or "").strip() and (token or "").strip():
        return TursoDB(url, token)
    if path is None:
        raise ValueError("open_db needs a path or a turso url and token")
    return SQLiteDB(path)
