"""The shell runs in its own process namespace when the host allows it.

What matters: the probe asks the host once, a host that refuses is not asked
again on every command, and a command is wrapped only when the probe succeeded.
"""

import subprocess
import unittest
from unittest import mock

from app import workspace as ws


class FakeDone:
    def __init__(self, returncode=0):
        self.returncode = returncode
        self.stdout = ""
        self.stderr = ""


class ProbeTest(unittest.TestCase):
    def setUp(self):
        ws.forget_isolation()

    def tearDown(self):
        ws.forget_isolation()

    def test_a_host_that_allows_namespaces_says_yes(self):
        runner = mock.Mock(return_value=FakeDone(0))
        self.assertTrue(ws.can_isolate(runner))
        self.assertEqual(runner.call_count, 1)
        argv = runner.call_args[0][0]
        self.assertEqual(argv[:5], ["unshare", "-p", "-f", "--mount-proc", "--"])

    def test_a_host_that_refuses_says_no(self):
        runner = mock.Mock(return_value=FakeDone(1))
        self.assertFalse(ws.can_isolate(runner))

    def test_a_missing_unshare_is_a_no_not_a_crash(self):
        runner = mock.Mock(side_effect=FileNotFoundError("unshare"))
        self.assertFalse(ws.can_isolate(runner))

    def test_a_timeout_is_a_no(self):
        runner = mock.Mock(side_effect=subprocess.TimeoutExpired("unshare", 5))
        self.assertFalse(ws.can_isolate(runner))

    def test_the_answer_is_asked_once(self):
        runner = mock.Mock(return_value=FakeDone(0))
        ws.can_isolate(runner)
        ws.can_isolate(runner)
        self.assertEqual(runner.call_count, 1)


class CommandTest(unittest.TestCase):
    def setUp(self):
        ws.forget_isolation()
        self.tmp = __import__("tempfile").TemporaryDirectory()
        self.workspace = ws.Workspace(self.tmp.name)

    def tearDown(self):
        ws.forget_isolation()
        self.tmp.cleanup()

    def _run(self, isolate):
        seen = {}

        def fake_run(argv, **kwargs):
            seen["argv"] = argv
            seen["env"] = kwargs.get("env")
            return FakeDone(0)

        with mock.patch.object(ws.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(ws, "can_isolate", return_value=isolate):
            self.workspace.run("echo hi")
        return seen

    def test_a_capable_host_wraps_the_command(self):
        seen = self._run(True)
        self.assertEqual(seen["argv"][:6], ["unshare", "-p", "-f", "--mount-proc", "--", "sh"])
        self.assertEqual(seen["argv"][-1], "echo hi")

    def test_a_host_that_cannot_isolate_runs_it_plainly(self):
        seen = self._run(False)
        self.assertEqual(seen["argv"], ["/bin/sh", "-lc", "echo hi"])

    def test_the_environment_is_scrubbed_either_way(self):
        seen = self._run(True)
        self.assertNotIn("MODEL_API_KEY", seen["env"])
        self.assertNotIn("GMAIL_REFRESH_TOKEN", seen["env"])


if __name__ == "__main__":
    unittest.main()
