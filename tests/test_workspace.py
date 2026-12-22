import os
import tempfile
import unittest
from pathlib import Path

from app.workspace import Workspace, WorkspaceError


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Workspace(self.tmp.name, shell_timeout=10)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_and_read_roundtrip(self):
        self.workspace.write_text("notes/a.txt", "hello")
        self.assertEqual(self.workspace.read_text("notes/a.txt"), "hello")
        self.assertIn("notes/", self.workspace.list_dir("."))
        self.assertIn("a.txt", self.workspace.list_dir("notes"))

    def test_path_escape_is_refused(self):
        for bad in ("../outside.txt", "/etc/passwd", "../../etc/passwd"):
            with self.assertRaises(WorkspaceError):
                self.workspace.resolve(bad)

    def test_absolute_path_inside_workspace_is_allowed(self):
        target = Path(self.tmp.name) / "inside.txt"
        self.workspace.write_text(str(target), "x")
        self.assertTrue(target.exists())

    def test_shell_runs_in_workspace(self):
        out = self.workspace.run("pwd")
        self.assertIn("exit code 0", out)
        self.assertIn(Path(self.tmp.name).resolve().name, out)

    def test_shell_refuses_to_name_a_secret(self):
        # The environment is whitelisted, and the guard also refuses a command
        # that mentions a secret by name, so neither route is open.
        os.environ["MODEL_API_KEY"] = "super-secret-key"
        try:
            with self.assertRaises(WorkspaceError):
                self.workspace.run("echo key=[$MODEL_API_KEY]")
        finally:
            os.environ.pop("MODEL_API_KEY", None)

    def test_shell_hides_secrets_from_the_child_environment(self):
        os.environ["MODEL_API_KEY"] = "super-secret-key"
        try:
            out = self.workspace.run("echo hi && id -u >/dev/null && echo done")
        finally:
            os.environ.pop("MODEL_API_KEY", None)
        self.assertIn("done", out)
        self.assertNotIn("super-secret", out)

    def test_shell_timeout(self):
        out = self.workspace.run("sleep 5", timeout=1)
        self.assertIn("timed out", out)

    def test_read_missing_file(self):
        with self.assertRaises(WorkspaceError):
            self.workspace.read_text("nope.txt")


if __name__ == "__main__":
    unittest.main()
