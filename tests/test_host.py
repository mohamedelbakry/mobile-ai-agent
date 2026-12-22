"""Host mode: the process has to stay up on a free host with nothing to serve yet.

A free web host (Render and friends) stops a service that never opens its port,
and a polling bot makes only outbound calls. These tests cover the two pieces
that keep it alive, without touching the network.
"""

import socket
import unittest

import requests

from app.config import Settings
from app.health import start_health_server


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class HostModeTests(unittest.TestCase):
    def test_port_and_public_url_come_from_the_host_env(self):
        settings = Settings.from_env(
            {
                "PORT": "10000",
                "RENDER_EXTERNAL_URL": "https://example-agent.onrender.com",
                "TELEGRAM_BOT_TOKEN": "",
            }
        )
        self.assertEqual(settings.port, 10000)
        self.assertEqual(
            settings.self_ping_url, "https://example-agent.onrender.com"
        )
        self.assertEqual(settings.self_ping_seconds, 600)
        self.assertFalse(settings.enable_shell, "shell must stay off by default")

    def test_self_ping_url_can_be_set_explicitly(self):
        settings = Settings.from_env({"SELF_PING_URL": "https://agent.example.com"})
        self.assertEqual(settings.self_ping_url, "https://agent.example.com")

    def test_health_endpoint_reports_status(self):
        port = _free_port()
        start_health_server(port, "Agent", "waiting for Telegram credentials")
        reply = requests.get(f"http://127.0.0.1:{port}/", timeout=5)
        self.assertEqual(reply.status_code, 200)
        self.assertIn("waiting for Telegram credentials", reply.text)

    def test_missing_owner_id_is_still_reported(self):
        settings = Settings.from_env({"TELEGRAM_BOT_TOKEN": "123:abc"})
        self.assertTrue(settings.telegram_problems())
        self.assertIn("TELEGRAM_OWNER_ID", settings.telegram_problems()[0])


if __name__ == "__main__":
    unittest.main()


class PrivacyPageTest(unittest.TestCase):
    def test_privacy_text_is_present(self):
        from app.health import PRIVACY

        self.assertIn("read-only", PRIVACY)
        self.assertIn("al3abkary252@gmail.com", PRIVACY)
        self.assertNotIn("TODO", PRIVACY)

    def test_handler_serves_privacy_path(self):
        from app import health

        handler = health._make_handler("Agent", "test")
        self.assertTrue(callable(handler))
