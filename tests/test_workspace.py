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

    def test_shell_is_not_isolation_but_hides_secrets(self):
        os.environ["MODEL_API_KEY"] = "super-secret-key"
        os.environ["TELEGRAM_BOT_TOKEN"] = "super-secret-token"
        try:
            out = self.workspace.run("echo key=[$MODEL_API_KEY] token=[$TELEGRAM_BOT_TOKEN]")
        finally:
            os.environ.pop("MODEL_API_KEY", None)
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
        self.assertIn("key=[]", out)
        self.assertIn("token=[]", out)
        self.assertNotIn("super-secret", out)

    def test_shell_timeout(self):
        out = self.workspace.run("sleep 5", timeout=1)
        self.assertIn("timed out", out)

    def test_read_missing_file(self):
        with self.assertRaises(WorkspaceError):
            self.workspace.read_text("nope.txt")


if __name__ == "__main__":
    unittest.main()
