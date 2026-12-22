"""Scheduled tasks: read the time, keep it, run it, reschedule it."""

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from app.schedules import (
    ScheduleStore,
    Scheduler,
    add_schedule_tools,
    parse_duration,
    parse_when,
)
from app.tools import Tools


class ParseTests(unittest.TestCase):
    def test_durations(self):
        self.assertEqual(parse_duration("30m"), 1800)
        self.assertEqual(parse_duration("+2h"), 7200)
        self.assertEqual(parse_duration("3 days"), 259200)
        self.assertIsNone(parse_duration("tomorrow"))

    def test_relative_time_is_in_the_future(self):
        due = parse_when("15m")
        self.assertIsNotNone(due)
        delta = (due - datetime.now(timezone.utc)).total_seconds()
        self.assertTrue(800 < delta <= 900)

    def test_local_time_is_read_in_the_owners_timezone(self):
        due = parse_when("2026-12-23 08:00", "Africa/Cairo")
        self.assertEqual(due.hour, 6)  # Cairo is UTC+2 in December
        self.assertEqual(due.minute, 0)

    def test_garbage_is_rejected(self):
        self.assertIsNone(parse_when("next tuesday-ish"))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "memory.db")
        self.store = ScheduleStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_add_list_and_survive_a_reopen(self):
        task = self.store.add("check the news", "10m")
        self.assertEqual(task["id"], 1)
        self.store.close()
        again = ScheduleStore(self.path)
        try:
            rows = again.all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["prompt"], "check the news")
        finally:
            again.close()
        self.store = ScheduleStore(self.path)

    def test_due_only_returns_what_is_due(self):
        soon = self.store.add("soon", "0s")
        self.store.add("later", "2h")
        due = self.store.due()
        self.assertEqual([t["id"] for t in due], [soon["id"]])

    def test_one_shot_switches_off_and_repeat_reschedules(self):
        one = self.store.add("one shot", "0s")
        repeat = self.store.add("every hour", "0s", every="1h")
        for task in self.store.due():
            self.store.finish(task["id"], "done")
        active = {t["id"]: t for t in self.store.all()}
        self.assertNotIn(one["id"], active)
        self.assertIn(repeat["id"], active)
        next_due = datetime.fromisoformat(active[repeat["id"]]["due_at"])
        self.assertGreater(next_due, datetime.now(timezone.utc) + timedelta(minutes=50))

    def test_cancel(self):
        task = self.store.add("stop me", "5m")
        self.assertTrue(self.store.cancel(task["id"]))
        self.assertFalse(self.store.cancel(task["id"]))
        self.assertEqual(self.store.all(), [])

    def test_bad_time_is_a_clear_error(self):
        with self.assertRaises(ValueError):
            self.store.add("x", "sometime")


class SchedulerTests(unittest.TestCase):
    def test_due_task_runs_and_notifies(self):
        tmp = tempfile.TemporaryDirectory()
        store = ScheduleStore(os.path.join(tmp.name, "memory.db"))
        ran: list[str] = []
        sent: list[str] = []
        try:
            store.add("say good morning", "0s")
            scheduler = Scheduler(
                store, run=lambda text: ran.append(text) or "good morning",
                notify=sent.append,
            )
            scheduler.run_once()
            self.assertEqual(len(ran), 1)
            self.assertIn("say good morning", ran[0])
            self.assertIn("good morning", sent[0])
            self.assertEqual(store.all(), [], "a one-shot is finished")
        finally:
            store.close()
            tmp.cleanup()

    def test_a_failing_task_does_not_stop_the_scheduler(self):
        tmp = tempfile.TemporaryDirectory()
        store = ScheduleStore(os.path.join(tmp.name, "memory.db"))
        try:
            store.add("boom", "0s")
            scheduler = Scheduler(store, run=lambda text: (_ for _ in ()).throw(RuntimeError("x")))
            answers = scheduler.run_once()
            self.assertIn("failed", answers[0])
            self.assertEqual(store.all(), [])
        finally:
            store.close()
            tmp.cleanup()


class ToolTests(unittest.TestCase):
    def test_tools_round_trip(self):
        tmp = tempfile.TemporaryDirectory()
        store = ScheduleStore(os.path.join(tmp.name, "memory.db"))
        tools = Tools()
        add_schedule_tools(tools, store)
        try:
            out = tools.call("schedule_task", {"prompt": "send the daily status", "every": "1d"})
            self.assertIn("scheduled #1", out)
            self.assertIn("send the daily status", tools.call("list_tasks", {}))
            self.assertIn("canceled task #1", tools.call("cancel_task", {"task_id": 1}))
            self.assertEqual(tools.call("list_tasks", {}), "nothing scheduled")
        finally:
            store.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
