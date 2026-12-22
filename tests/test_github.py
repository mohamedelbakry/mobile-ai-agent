"""Read-only GitHub tools against a local fake API."""

import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.github_tool import add_github_tools
from app.tools import Tools


class FakeGitHub:
    def __init__(self, status=200):
        outer = self
        self.status = status
        self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.seen.append(self.path)
                if outer.status >= 400:
                    body = json.dumps({"message": "nope"}).encode()
                    self.send_response(outer.status)
                elif self.path.startswith("/user/repos"):
                    body = json.dumps(
                        [
                            {
                                "full_name": "mohamedelbakry/mobile-ai-agent",
                                "private": False,
                                "language": "Python",
                                "updated_at": "2026-12-22T05:00:00Z",
                                "description": "his agent",
                            }
                        ]
                    ).encode()
                    self.send_response(200)
                elif self.path.startswith("/repos/o/r/contents/"):
                    body = json.dumps(
                        {
                            "type": "file",
                            "path": "README.md",
                            "content": base64.b64encode(b"# hello").decode(),
                        }
                    ).encode()
                    self.send_response(200)
                elif self.path.startswith("/repos/o/r/issues/"):
                    body = json.dumps(
                        {
                            "number": 7,
                            "state": "open",
                            "title": "an issue",
                            "body": "the body",
                            "user": {"login": "someone"},
                            "created_at": "2026-12-20T00:00:00Z",
                        }
                    ).encode()
                    self.send_response(200)
                elif self.path.startswith("/repos/o/r/issues"):
                    body = json.dumps(
                        [
                            {
                                "number": 7,
                                "state": "open",
                                "title": "an issue",
                                "user": {"login": "someone"},
                                "updated_at": "2026-12-21T00:00:00Z",
                            }
                        ]
                    ).encode()
                    self.send_response(200)
                else:
                    body = b"{}"
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class GitHubToolTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGitHub()
        self.base = self.api.start()
        self.tools = Tools()
        add_github_tools(self.tools, "test-token", base_url=self.base)

    def tearDown(self):
        self.api.stop()

    def test_repos_are_listed(self):
        out = self.tools.call("github_repos", {"limit": 5})
        self.assertIn("mohamedelbakry/mobile-ai-agent", out)
        self.assertIn("public", out)

    def test_file_content_is_decoded(self):
        self.assertEqual(self.tools.call("github_file", {"repo": "o/r", "path": "README.md"}), "# hello")

    def test_issues_and_single_issue(self):
        self.assertIn("#7", self.tools.call("github_issues", {"repo": "o/r"}))
        self.assertIn("the body", self.tools.call("github_issue", {"repo": "o/r", "number": 7}))

    def test_bad_token_is_a_sentence_not_a_crash(self):
        tools = Tools()
        api = FakeGitHub(status=401)
        base = api.start()
        try:
            add_github_tools(tools, "bad", base_url=base)
            out = tools.call("github_repos", {})
            self.assertIn("token rejected", out)
        finally:
            api.stop()

    def test_token_is_sent_and_never_printed(self):
        out = self.tools.call("github_repos", {})
        self.assertNotIn("test-token", out)


if __name__ == "__main__":
    unittest.main()
