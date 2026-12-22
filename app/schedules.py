"""Scheduled tasks: things the agent does later, without being asked again.

The schedule lives in the same SQLite file as the memory, so it survives a
restart of the process. A small thread checks for due work every half minute
and runs it through the agent, then either reschedules it or switches it off.

Times are stored in UTC. A time without an offset is read in TASK_TIMEZONE
(Africa/Cairo by default), because "every morning at 8" means the owner's
morning, not the server's.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .store import SQLiteDB

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DEFAULT_TZ = "Africa/Cairo"
TICK_SECONDS = 30
MAX_PROMPT_CHARS = 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt      TEXT NOT NULL,
    due_at      TEXT NOT NULL,
    every_secs  INTEGER,
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    last_run_at TEXT,
    last_result TEXT
);
"""

_DURATION = re.compile(r"^\s*\+?\s*(\d+)\s*(s|sec|secs|m|min|mins|h|hr|hrs|d|day|days)\s*$", re.I)


def parse_duration(text: str) -> int | None:
    """'30m', '+2h', '3 days' -> seconds. None when it is not a duration."""
    match = _DURATION.match(text or "")
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    factor = {"s": 1, "sec": 1, "secs": 1, "m": 60, "min": 60, "mins": 60,
              "h": 3600, "hr": 3600, "hrs": 3600, "d": 86400, "day": 86400,
              "days": 86400}[unit]
    return amount * factor


def _tz(name: str):
    if ZoneInfo is None:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def parse_when(text: str, tz_name: str = DEFAULT_TZ) -> datetime | None:
    """A due time from what a person would say, in UTC.

    Accepts a duration ('30m', '+2h', 'in 3 days' is not accepted - the model
    is told to send '3d'), or an ISO-ish local time like '2026-12-23 08:00'.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    seconds = parse_duration(raw)
    if seconds is not None:
        return datetime.now(timezone.utc) + timedelta(seconds=seconds)
    cleaned = raw.replace("T", " ").replace("Z", "+00:00")
    for fmt in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            parsed = datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_tz(tz_name))
        return parsed.astimezone(timezone.utc)
    return None


class ScheduleStore:
    """Where the schedule lives. Safe from more than one thread."""

    def __init__(self, db, tz_name: str = DEFAULT_TZ) -> None:
        """`db` is a path (a local file) or an open store from app.store."""
        self.tz_name = tz_name
        self._lock = threading.RLock()
        if hasattr(db, "execute"):
            self._db = db
            self.path = getattr(db, "path", None)
        else:
            self.path = Path(db)
            self._db = SQLiteDB(self.path)
        with self._lock:
            self._db.executescript(SCHEMA)
            self._db.commit()

    # ------------------------------------------------------------------ writing
    def add(self, prompt: str, when: str, every: str = "") -> dict:
        prompt = (prompt or "").strip()[:MAX_PROMPT_CHARS]
        if not prompt:
            raise ValueError("empty task")
        due = parse_when(when, self.tz_name)
        if due is None:
            raise ValueError(f"could not read a time from {when!r}")
        every_secs = parse_duration(every) if (every or "").strip() else None
        if (every or "").strip() and every_secs is None:
            raise ValueError(f"could not read a repeat interval from {every!r}")
        if every_secs is not None and every_secs < 60:
            every_secs = 60
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO scheduled_tasks (prompt, due_at, every_secs, enabled, created_at)"
                " VALUES (?, ?, ?, 1, ?)",
                (prompt, due.isoformat(timespec="seconds"), every_secs,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            self._db.commit()
            row = self._db.execute(
                "SELECT * FROM scheduled_tasks WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return dict(row)

    def cancel(self, task_id: int) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE scheduled_tasks SET enabled = 0 WHERE id = ? AND enabled = 1",
                (int(task_id),),
            )
            self._db.commit()
            return bool(cur.rowcount)

    def finish(self, task_id: int, result: str = "") -> None:
        """Record a run: reschedule a repeating task, switch off a one-shot."""
        now = datetime.now(timezone.utc)
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM scheduled_tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            if row is None:
                return
            every = row["every_secs"]
            due = (now + timedelta(seconds=int(every))).isoformat(timespec="seconds") if every else row["due_at"]
            enabled = 1 if every else 0
            self._db.execute(
                "UPDATE scheduled_tasks SET due_at = ?, enabled = ?, last_run_at = ?, last_result = ?"
                " WHERE id = ?",
                (due, enabled, now.isoformat(timespec="seconds"), (result or "")[:500], int(task_id)),
            )
            self._db.commit()

    # ------------------------------------------------------------------ reading
    def all(self, include_disabled: bool = False) -> list[dict]:
        query = "SELECT * FROM scheduled_tasks"
        if not include_disabled:
            query += " WHERE enabled = 1"
        with self._lock:
            rows = self._db.execute(query + " ORDER BY due_at").fetchall()
        return [dict(row) for row in rows]

    def due(self, now: datetime | None = None) -> list[dict]:
        stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM scheduled_tasks WHERE enabled = 1 AND due_at <= ? ORDER BY due_at",
                (stamp,),
            ).fetchall()
        return [dict(row) for row in rows]

    def describe(self, task: dict) -> str:
        due = datetime.fromisoformat(task["due_at"]).astimezone(_tz(self.tz_name))
        when = due.strftime("%Y-%m-%d %H:%M")
        repeat = f", every {int(task['every_secs']) // 60}m" if task.get("every_secs") else ""
        return f"#{task['id']} at {when} ({self.tz_name}){repeat}: {task['prompt']}"

    def close(self) -> None:
        with self._lock:
            self._db.close()


class Scheduler:
    """A background thread that runs what is due and reports the result."""

    def __init__(self, store: ScheduleStore, run, notify=None) -> None:
        self.store = store
        self.run = run            # run(prompt) -> answer
        self.notify = notify      # notify(text) -> None, optional
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception:  # a broken task must never kill the scheduler
                pass
            self._stop.wait(TICK_SECONDS)

    def run_once(self) -> list[str]:
        answers = []
        for task in self.store.due():
            text = f"[scheduled task #{task['id']}] {task['prompt']}"
            try:
                answer = self.run(text)
            except Exception as exc:  # noqa: BLE001
                answer = f"scheduled task failed: {type(exc).__name__}: {exc}"
            self.store.finish(task["id"], answer)
            answers.append(answer)
            if self.notify:
                try:
                    self.notify(f"⏰ {task['prompt']}\n\n{answer}")
                except Exception:
                    pass
        return answers


def add_schedule_tools(tools, store: ScheduleStore) -> None:
    """Register schedule_task / list_tasks / cancel_task on a Tools registry."""
    from .tools import Tool, _obj

    def schedule_task(prompt: str, at: str = "", every: str = "") -> str:
        when = at or (every and "0s")
        if not when:
            return "error: give me a time (at) or a repeat interval (every)"
        task = store.add(prompt, when, every)
        return "scheduled " + store.describe(task)

    def list_tasks() -> str:
        tasks = store.all()
        if not tasks:
            return "nothing scheduled"
        return "\n".join(store.describe(task) for task in tasks)

    def cancel_task(task_id: int) -> str:
        return f"canceled task #{task_id}" if store.cancel(task_id) else f"no active task #{task_id}"

    tools.add(
        Tool(
            "schedule_task",
            "Do something later, or on a repeat, without the owner asking again. "
            "at: '30m' or '+2h' from now, or a local time like '2026-12-23 08:00'. "
            "every: '6h', '1d'. A repeating task is rescheduled after each run.",
            _obj(
                {
                    "prompt": {"type": "string", "description": "What to do when it fires"},
                    "at": {"type": "string", "description": "When: '30m', '+2h', or 'YYYY-MM-DD HH:MM'"},
                    "every": {"type": "string", "description": "Optional repeat: '6h', '1d'"},
                },
                ["prompt"],
            ),
            schedule_task,
        )
    )
    tools.add(
        Tool(
            "list_tasks",
            "List the scheduled tasks that are still active.",
            _obj({}, []),
            list_tasks,
        )
    )
    tools.add(
        Tool(
            "cancel_task",
            "Cancel a scheduled task by its number.",
            _obj({"task_id": {"type": "integer", "description": "Task number"}}, ["task_id"]),
            cancel_task,
        )
    )
