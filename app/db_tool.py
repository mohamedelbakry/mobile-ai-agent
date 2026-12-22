"""Real SQL over his own database, read-only, bounded.

His memory and his scheduled tasks already live in a libSQL database (Turso),
which is SQLite's dialect and is hosted, so it survives a redeploy. This gives
the agent a way to actually query it: which tables exist, how many rows, what a
particular row says - instead of guessing from the memory files.

Two rules, in code:

- SELECT and WITH only. No INSERT, no UPDATE, no DELETE, no DDL. His memory is
  not something a model gets to rewrite with a clever sentence.
- Bounded: a row cap and a character cap per cell, so one wide table cannot fill
  the phone screen or the model's context.
"""

from __future__ import annotations

import re

MAX_ROWS = 50
MAX_CELL_CHARS = 300
READ_ONLY = re.compile(r"^\s*(select|with)\b", re.I)
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex)\b",
    re.I,
)


class DatabaseError(Exception):
    pass


def _guard(sql: str) -> str:
    statement = (sql or "").strip().rstrip(";").strip()
    if not statement:
        raise DatabaseError("no SQL given")
    if ";" in statement:
        raise DatabaseError("one statement at a time, please")
    if not READ_ONLY.match(statement):
        raise DatabaseError("only SELECT and WITH are allowed: this is a read-only window")
    if FORBIDDEN.search(statement):
        raise DatabaseError("that keyword is not allowed here; reads only")
    if not re.search(r"\blimit\b", statement, re.I):
        statement += f" LIMIT {MAX_ROWS}"
    return statement


def _short(value) -> str:
    if value is None:
        return "NULL"
    text = str(value)
    text = text.replace("\n", " ").strip()
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS] + "..."
    return text


def tables(db) -> str:
    rows = db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    names = [row.get("name") for row in rows if row.get("name")]
    if not names:
        return "the database has no tables yet"
    counts = []
    for name in names:
        try:
            got = db.execute(f'SELECT count(*) AS n FROM "{name}"').fetchone()
            counts.append(f"{name} ({got.get('n') if got else '?'} rows)")
        except Exception:
            counts.append(name)
    return "tables: " + ", ".join(counts)


def query(db, sql: str) -> str:
    statement = _guard(sql)
    try:
        rows = db.execute(statement).fetchall()
    except Exception as exc:  # the database's own words are the useful part
        raise DatabaseError(f"the query failed: {type(exc).__name__}: {exc}") from exc
    if not rows:
        return "no rows"
    columns = list(rows[0].keys())
    lines = [" | ".join(columns)]
    for row in rows[:MAX_ROWS]:
        lines.append(" | ".join(_short(row.get(column)) for column in columns))
    if len(rows) > MAX_ROWS:
        lines.append(f"... ({len(rows)} rows, showing {MAX_ROWS})")
    return "\n".join(lines)


def add_database_tools(tools, db) -> None:
    """Register db_tables and db_query against his own database."""
    from .tools import Tool, _obj

    tools.add(
        Tool(
            "db_tables",
            "List the tables in the owner's own database and how many rows each one "
            "holds. Start here before writing a query.",
            _obj({}, []),
            lambda: tables(db),
        )
    )
    tools.add(
        Tool(
            "db_query",
            "Run one read-only SQL query (SELECT or WITH) against the owner's own "
            "database - his memory and his scheduled tasks. Use it for counts, dates, "
            "and real answers instead of guesses. Writes are refused.",
            _obj(
                {"sql": {"type": "string", "description": "One SELECT or WITH statement"}},
                ["sql"],
            ),
            lambda sql: query(db, sql),
        )
    )
