import time
import unittest

import app.agent as agent_mod
from app.agent import Agent
from app.tools import build_tools
from app.webchat import Jobs


class SlowModel:
    native_tools = True

    def __init__(self, steps=50):
        self.steps = steps
        self.calls = 0

    def complete(self, messages, tools=None):
        self.calls += 1
        return {
            "content": "",
            "tool_calls": [
                {"id": f"c{self.calls}", "function": {"name": "list_files", "arguments": "{}"}}
            ],
        }


class BudgetTest(unittest.TestCase):
    def test_a_turn_stops_itself_at_the_budget(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.TemporaryDirectory()
        tools = build_tools(Path(tmp.name), enable_browser=False, enable_shell=False)
        agent = Agent(llm=SlowModel(), tools=tools, max_steps=50, turn_budget_seconds=20)
        real = agent_mod.time.monotonic
        clock = {"t": 0.0}

        def fake_clock():
            clock["t"] += 60
            return clock["t"]

        agent_mod.time.monotonic = fake_clock
        try:
            out = agent.run("do something big")
        finally:
            agent_mod.time.monotonic = real
            tmp.cleanup()
        self.assertIn("20", out)
        self.assertEqual(agent.last_stop_reason, "budget")


class JobsTimeoutTest(unittest.TestCase):
    def test_a_stuck_job_answers_and_the_queue_moves_on(self):
        def respond(key, text):
            if text == "slow":
                time.sleep(3)
                return "late"
            return "quick"

        jobs = Jobs(respond, timeout=1)
        slow_id = jobs.submit("slow")
        quick_id = jobs.submit("quick")
        deadline = time.time() + 15
        quick = None
        while time.time() < deadline:
            quick = jobs.get(quick_id)
            if quick and quick["status"] != "pending":
                break
            time.sleep(0.2)
        self.assertEqual(quick["status"], "done")
        self.assertEqual(quick["reply"], "quick", "the next message is not blocked")
        slow = jobs.get(slow_id)
        self.assertEqual(slow["status"], "done")
        self.assertIn("\u23f1", slow["reply"])  # a sentence with the clock, not a spinner
        self.assertNotEqual(slow["reply"], "late")
        self.assertEqual(jobs.stuck, 1)


if __name__ == "__main__":
    unittest.main()


class WorkerResilienceTest(unittest.TestCase):
    """A dead or crashing worker must not leave messages unanswered."""

    def test_a_crashing_job_does_not_kill_the_worker(self):
        calls = {"n": 0}

        def respond(key, text):
            calls["n"] += 1
            if text == "boom":
                raise RuntimeError("something broke outside the usual path")
            return "fine"

        jobs = Jobs(respond, timeout=5)
        jobs.submit("boom")
        ok_id = jobs.submit("ok")
        deadline = time.time() + 10
        got = None
        while time.time() < deadline:
            got = jobs.get(ok_id)
            if got and got["status"] != "pending":
                break
            time.sleep(0.1)
        self.assertEqual(got["status"], "done")
        self.assertEqual(got["reply"], "fine")

    def test_a_dead_worker_is_restarted_by_the_watchdog(self):
        def respond(key, text):
            return "alive"

        jobs = Jobs(respond, timeout=5)
        # kill the worker on purpose
        jobs._worker = type("Dead", (), {"is_alive": lambda self: False})()
        import threading

        threading.Thread(target=jobs.watchdog, kwargs={"every": 0.2}, daemon=True).start()
        job_id = jobs.submit("anything")
        deadline = time.time() + 10
        got = None
        while time.time() < deadline:
            got = jobs.get(job_id)
            if got and got["status"] != "pending":
                break
            time.sleep(0.2)
        self.assertEqual(got["status"], "done")
        self.assertEqual(got["reply"], "alive")
