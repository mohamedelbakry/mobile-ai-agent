"""Read-only Gmail tools against a local fake API and token endpoint."""

import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.gmail_tool import add_gmail_tools
from app.tools import Tools


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class FakeGoogle:
    def __init__(self):
        outer = self
        self.token_calls = 0

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                outer.token_calls += 1
                body = json.dumps({"access_token": "at-123", "expires_in": 3600}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                if self.path.startswith("/messages/"):
                    body = json.dumps(
                        {
                            "id": "abc",
                            "payload": {
                                "mimeType": "multipart/alternative",
                                "headers": [
                                    {"name": "From", "value": "boss@example.com"},
                                    {"name": "To", "value": "al3abkary252@gmail.com"},
                                    {"name": "Subject", "value": "Invoice"},
                                    {"name": "Date", "value": "Mon, 22 Dec 2026 05:00:00 +0000"},
                                ],
                                "parts": [
                                    {"mimeType": "text/plain", "body": {"data": _b64("pay me 100")}},
                                ],
                            },
                        }
                    ).encode()
                else:
                    body = json.dumps({"messages": [{"id": "abc"}]}).encode()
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
        base = f"http://127.0.0.1:{self.port}"
        return f"{base}/token", base

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class GmailToolTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeGoogle()
        self.token_url, self.base = self.api.start()
        self.tools = Tools()
        add_gmail_tools(
            self.tools,
            "cid",
            "secret",
            "refresh",
            token_url=self.token_url,
            api_base=self.base,
        )

    def tearDown(self):
        self.api.stop()

    def test_search_returns_id_and_subject(self):
        out = self.tools.call("gmail_search", {"query": "invoice", "limit": 3})
        self.assertIn("abc", out)
        self.assertIn("Invoice", out)

    def test_read_returns_the_body(self):
        out = self.tools.call("gmail_read", {"message_id": "abc"})
        self.assertIn("pay me 100", out)
        self.assertIn("boss@example.com", out)

    def test_access_token_is_cached(self):
        self.tools.call("gmail_search", {"query": "a"})
        self.tools.call("gmail_search", {"query": "b"})
        self.assertEqual(self.api.token_calls, 1, "should not refresh twice")

    def test_no_sending_tool_is_registered(self):
        self.assertFalse([n for n in self.tools.names() if "send" in n])
        self.assertEqual(sorted(self.tools.names()), ["gmail_read", "gmail_search"])


if __name__ == "__main__":
    unittest.main()
