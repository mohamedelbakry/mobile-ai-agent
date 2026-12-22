"""Security recon: real lookups, and a scanner that refuses what it must not touch."""

import socket
import unittest

import app.security as sec


class FakeReply:
    def __init__(self, status=200, payload=None, text="", headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._payload


class PortRuleTest(unittest.TestCase):
    def test_parse_ports_accepts_lists_and_ranges(self):
        self.assertEqual(sec.parse_ports("22,80"), [22, 80])
        self.assertEqual(sec.parse_ports("1-5"), [1, 2, 3, 4, 5])
        self.assertEqual(sec.parse_ports("80-70"), list(range(70, 81)))

    def test_parse_ports_refuses_a_flood(self):
        with self.assertRaises(sec.SecurityError) as ctx:
            sec.parse_ports("1-1024")
        self.assertIn("too many ports", str(ctx.exception))

    def test_scanning_a_stranger_is_refused_before_any_socket(self):
        with self.assertRaises(sec.SecurityError) as ctx:
            sec.port_scan("someone-elses-server.example", "80")
        self.assertIn("will not scan", str(ctx.exception))
        self.assertIn("SCAN_ALLOWED_HOSTS", str(ctx.exception))

    def test_an_extra_allowed_host_can_be_granted(self):
        real = sec.socket.create_connection

        def fake_connect(address, timeout=None):
            raise OSError("closed")

        sec.socket.create_connection = fake_connect
        try:
            out = sec.port_scan("mine.example.com", "80", allowed_extra="mine.example.com")
        finally:
            sec.socket.create_connection = real
        self.assertIn("no open ports", out)

    def test_an_open_port_is_reported(self):
        real = sec.socket.create_connection

        class Sock:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_connect(address, timeout=None):
            host, port = address
            if port == 80:
                return Sock()
            raise OSError("closed")

        sec.socket.create_connection = fake_connect
        try:
            out = sec.port_scan("scanme.nmap.org", "22,80")
        finally:
            sec.socket.create_connection = real
        self.assertIn("open 1 of 2", out)
        self.assertIn("80", out)


class CveTest(unittest.TestCase):
    def setUp(self):
        self.real = sec.requests

    def tearDown(self):
        sec.requests = self.real

    def test_a_cve_list_is_readable(self):
        payload = {
            "totalResults": 1,
            "vulnerabilities": [
                {
                    "cve": {
                        "id": "CVE-2024-0001",
                        "published": "2024-01-02T00:00:00",
                        "descriptions": [{"lang": "en", "value": "A flaw in the thing."}],
                        "metrics": {
                            "cvssMetricV31": [
                                {"cvssData": {"baseSeverity": "HIGH", "baseScore": 8.1}}
                            ]
                        },
                    }
                }
            ],
        }

        class FakeRequests:
            @staticmethod
            def get(url, params=None, headers=None, timeout=None):
                return FakeReply(200, payload)

        sec.requests = FakeRequests()
        out = sec.cve_lookup("openssl", 1)
        self.assertIn("CVE-2024-0001", out)
        self.assertIn("HIGH 8.1", out)
        self.assertIn("A flaw in the thing", out)

    def test_nothing_found_is_a_sentence(self):
        class FakeRequests:
            @staticmethod
            def get(url, params=None, headers=None, timeout=None):
                return FakeReply(200, {"totalResults": 0, "vulnerabilities": []})

        sec.requests = FakeRequests()
        self.assertIn("no CVEs found", sec.cve_lookup("nothing-here"))

    def test_rate_limiting_is_explained(self):
        class FakeRequests:
            @staticmethod
            def get(url, params=None, headers=None, timeout=None):
                return FakeReply(403, {})

        sec.requests = FakeRequests()
        with self.assertRaises(sec.SecurityError) as ctx:
            sec.cve_lookup("openssl")
        self.assertIn("rate limiting", str(ctx.exception))


class SiteTechTest(unittest.TestCase):
    def setUp(self):
        self.real = sec.requests

    def tearDown(self):
        sec.requests = self.real

    def test_headers_and_missing_ones(self):
        class FakeRequests:
            @staticmethod
            def get(url, headers=None, timeout=None, allow_redirects=True):
                return FakeReply(
                    200,
                    text="<html><head><meta name='generator' content='WordPress 6'></head></html>",
                    headers={"Server": "nginx", "X-Powered-By": "PHP/8.2"},
                )

        sec.requests = FakeRequests()
        out = sec.site_tech("example.com")
        self.assertIn("nginx", out)
        self.assertIn("PHP/8.2", out)
        self.assertIn("WordPress 6", out)
        self.assertIn("strict-transport-security", out)


if __name__ == "__main__":
    unittest.main()
