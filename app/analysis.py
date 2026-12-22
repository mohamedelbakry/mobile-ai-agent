"""Data analysis that says what it did and where it stops.

He sends a CSV or a spreadsheet export and asks a real question about it. This
loads the file into an in-memory SQLite table (stdlib, no dependency), then
answers with SQL and prints a profile of the columns first, so a wrong question
is visible before a wrong answer is believed.

The ceiling is a measured number, not a hope: past MAX_ROWS the load is refused
with the actual count in the sentence, because the free host has 512 MB and a
file that does not fit must fail loudly rather than take the process down.
"""

from __future__ import annotations

import csv
import re
import sqlite3
import tempfile
import time
from pathlib import Path

MAX_ROWS = 50_000
MAX_CELLS_IN_PROFILE = 12
MAX_TEXT_CHARS = 200
READ_ONLY = re.compile(r"^\s*(select|with)\b", re.I)
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum)\b", re.I
)


class AnalysisError(Exception):
    pass


def _table_name(name: str = "") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", (name or "data").strip()) or "data"
    if cleaned[0].isdigit():
        cleaned = "t_" + cleaned
    return cleaned.lower()


def load(path, name: str = "data", max_rows: int = MAX_ROWS) -> tuple[sqlite3.Connection, str, int]:
    """Read a CSV into an in-memory table. Returns (connection, table, rows)."""
    target = Path(str(path))
    if not target.is_file():
        raise AnalysisError(f"no such file: {path}")
    if target.suffix.lower() not in (".csv", ".tsv", ".txt"):
        raise AnalysisError(
            f"{target.suffix or 'that file'} is not a CSV; convert it to CSV first "
            "(or send it as CSV) and I will analyse it"
        )
    delimiter = "\t" if target.suffix.lower() == ".tsv" else ","
    started = time.time()
    with target.open(newline="", encoding="utf-8", errors="replace") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration:
            raise AnalysisError("the file is empty")
        columns = [re.sub(r"[^A-Za-z0-9_]", "_", (col or f"col{i}").strip()) or f"col{i}"
                   for i, col in enumerate(header)]
        rows: list[list[str]] = []
        for index, row in enumerate(reader, start=2):
            if len(rows) >= max_rows:
                raise AnalysisError(
                    f"the file has more than {max_rows} data rows; I stopped at row "
                    f"{index} on purpose (the free host has 512 MB). Split it and send "
                    "the part you need."
                )
            rows.append(row)
    if not rows:
        raise AnalysisError("the file has a header but no data rows")
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    table = _table_name(name or target.stem)
    quoted = ", ".join(f'"{col}" TEXT' for col in columns)
    connection.execute(f'CREATE TABLE "{table}" ({quoted})')
    placeholders = ", ".join("?" for _ in columns)
    connection.executemany(
        f'INSERT INTO "{table}" VALUES ({placeholders})',
        [tuple((row[i] if i < len(row) else "")[:MAX_TEXT_CHARS] for i in range(len(columns)))
         for row in rows],
    )
    connection.commit()
    elapsed = time.time() - started
    if elapsed > 20:
        # Not an error: it worked, but say how slow it was so the next file is smaller.
        print(f"loaded {len(rows)} rows in {elapsed:.1f}s", flush=True)
    return connection, table, len(rows)


def profile(connection: sqlite3.Connection, table: str, rows: int) -> str:
    """Columns, a couple of example values, and how many are empty."""
    columns = [row["name"] for row in connection.execute(f'PRAGMA table_info("{table}")')]
    lines = [f'table "{table}": {rows} rows, {len(columns)} columns']
    for column in columns[:MAX_CELLS_IN_PROFILE]:
        stats = connection.execute(
            f'SELECT count(*) AS total, '
            f'sum(CASE WHEN "{column}" IS NULL OR trim("{column}") = \'\' THEN 1 ELSE 0 END) AS empty '
            f'FROM "{table}"'
        ).fetchone()
        samples = [
            row[0]
            for row in connection.execute(
                f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL '
                f'AND trim("{column}") != \'\' LIMIT 3'
            )
        ]
        example = ", ".join(str(sample)[:40] for sample in samples) or "no values"
        lines.append(
            f"- {column}: {stats['total']} rows, {stats['empty'] or 0} empty; e.g. {example}"
        )
    if len(columns) > MAX_CELLS_IN_PROFILE:
        lines.append(f"- ... {len(columns) - MAX_CELLS_IN_PROFILE} more columns")
    return "\n".join(lines)


def ask(connection: sqlite3.Connection, sql: str, limit: int = 50) -> str:
    """One read-only query over the loaded table."""
    statement = (sql or "").strip().rstrip(";").strip()
    if not statement:
        raise AnalysisError("no SQL given")
    if ";" in statement:
        raise AnalysisError("one statement at a time, please")
    if not READ_ONLY.match(statement):
        raise AnalysisError("only SELECT and WITH: this is a read-only view of your file")
    if FORBIDDEN.search(statement):
        raise AnalysisError("that keyword is not allowed here")
    if not re.search(r"\blimit\b", statement, re.I):
        statement += f" LIMIT {max(1, min(int(limit), 200))}"
    try:
        rows = connection.execute(statement).fetchall()
    except sqlite3.Error as exc:
        raise AnalysisError(f"the query failed: {exc}") from exc
    if not rows:
        return "no rows"
    columns = list(rows[0].keys())
    lines = [" | ".join(columns)]
    for row in rows:
        lines.append(" | ".join(str(row[column])[:80] for column in columns))
    return "\n".join(lines)


def add_analysis_tools(tools, workspace, restore=None) -> None:
    """Register analyse_file, which profiles a CSV and answers one query about it."""
    from .tools import Tool, _obj

    cache: dict[str, tuple[sqlite3.Connection, str, int]] = {}

    def analyse_file(path="", sql="", text=""):
        """A file in the workspace, or CSV text that is already in the message.

        Uploaded files do not survive a restart on a host with no persistent disk,
        so the CSV text a message already carries must be enough on its own.
        """
        if text and not path:
            scratch = Path(tempfile.mkdtemp(prefix="sanad-csv-")) / "inline.csv"
            scratch.write_text(text, encoding="utf-8")
            target = str(scratch)
        elif path:
            target = str(workspace.resolve(path))
            if restore is not None and not Path(target).is_file():
                # The container may have restarted since the upload: put it back.
                try:
                    restore(target)
                except Exception:
                    pass
        else:
            raise AnalysisError("give me a path to a CSV in the workspace, or its text")
        key = target
        if key not in cache:
            cache.clear()  # one file at a time: 512 MB is 512 MB
            cache[key] = load(target)
        connection, table, rows = cache[key]
        head = profile(connection, table, rows)
        if not sql:
            return head + "\n\nAsk a question with SQL over the table above."
        return head + "\n\n" + ask(connection, sql)

    tools.add(
        Tool(
            "analyse_file",
            "Load a CSV or TSV from the workspace and profile it (columns, empties, "
            "examples), then answer a SQL question about it. Read-only, one file at a "
            "time, up to 50,000 rows. Use it instead of eyeballing a spreadsheet.",
            _obj(
                {
                    "path": {"type": "string", "description": "CSV/TSV path in the workspace"},
                    "sql": {
                        "type": "string",
                        "description": "Optional SELECT over the loaded table",
                    },
                    "text": {
                        "type": "string",
                        "description": "CSV text itself, when there is no file on disk",
                    },
                },
                [],
            ),
            analyse_file,
        )
    )
