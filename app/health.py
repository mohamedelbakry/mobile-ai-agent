"""A tiny HTTP health endpoint.

Free hosts that expect a web service (Hugging Face Spaces, Render, Koyeb) kill a
container that never opens a port. A Telegram bot only makes outbound calls, so
this gives those platforms something to check. Enabled when PORT is set.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


def _make_handler(agent_name: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            body = f"{agent_name} is running\n".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # keep the logs quiet
            return

    return Handler


def start_health_server(port: int, agent_name: str = "agent") -> threading.Thread:
    server = HTTPServer(("0.0.0.0", int(port)), _make_handler(agent_name))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread
