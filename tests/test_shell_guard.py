import unittest

from app.workspace import Workspace, WorkspaceError


class ShellGuardTest(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace("/tmp/guard-workspace")

    def refused(self, command):
        with self.assertRaises(WorkspaceError):
            self.ws.guard(command) if hasattr(self.ws, "guard") else __import__(
                "app.workspace", fromlist=["guard"]
            ).guard(command)

    def test_refuses_proc_and_env_reads(self):
        for command in (
            "cat /proc/1/environ",
            "tr '\\0' '\\n' < /proc/$PPID/environ",
            "printenv",
            "env",
            "set",
            "ps eww -p 1",
        ):
            self.refused(command)

    def test_refuses_secret_names(self):
        for command in ("echo $MODEL_API_KEY", "curl -d @/tmp/x $TELEGRAM_BOT_TOKEN"):
            self.refused(command)

    def test_allows_ordinary_commands(self):
        from app.workspace import guard

        for command in ("ls -la", "python3 -c 'print(1)'", "git status", "date"):
            guard(command)  # must not raise


if __name__ == "__main__":
    unittest.main()
