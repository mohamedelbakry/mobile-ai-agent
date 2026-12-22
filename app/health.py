"""A tiny HTTP health endpoint, and a keep-alive ping for free hosts.

Free hosts that expect a web service (Render, Koyeb) stop a container that never
opens a port. A Telegram bot only makes outbound calls, so this gives those
platforms something to check. Enabled when PORT is set.

The ping exists for the same reason: a free web service is stopped after about
15 minutes with no inbound request, and a polling bot never gets one. Pinging
our own public URL keeps the process (and the bot) alive.
"""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests


PRIVACY = """Privacy policy
This service is a private assistant run for one owner. It is not offered to the public.

What it reads: only the accounts the owner connects, with the owner's consent, and
only the scopes granted at that time (currently Gmail, read-only).

Where data goes: nowhere but the owner. The owner's messages and notes are kept in
the owner's own private database and on this host. Nothing is sold, shared or used
for advertising.

What it never does: send, delete or change anything in the owner's accounts without
the owner asking.

Contact: al3abkary252@gmail.com
"""


def _make_handler(agent_name: str, status: str):
    line = agent_name + " is running"
    if status:
        line = f"{agent_name} is up ({status})"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            path = (self.path or "/").split("?")[0].rstrip("/") or "/"
            if path == "/privacy":
                body = PRIVACY.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = (line + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # keep the logs quiet
            return

    return Handler


def start_health_server(
    port: int, agent_name: str = "agent", status: str = ""
) -> threading.Thread:
    server = HTTPServer(("0.0.0.0", int(port)), _make_handler(agent_name, status))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def start_self_ping(url: str, interval: int = 600) -> threading.Thread:
    """GET our own public URL every `interval` seconds, so a free host keeps us up.

    Silent on purpose: a failed ping is not worth a crash, and the next one
    comes soon enough.
    """

    def loop() -> None:
        while True:
            time.sleep(max(60, int(interval)))
            try:
                requests.get(url, timeout=20)
            except Exception:
                pass

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return thread
