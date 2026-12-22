import unittest

from app.browser_tool import BrowserError, Browserless, _strip_tags, _title


class FakeReply:
    def __init__(self, status_code=200, text=""):
        self.status_code = status_code
        self.text = text


class FakeRequests:
    def __init__(self, reply=None, exc=None):
        self.reply = reply
        self.exc = exc
        self.calls = []

    def post(self, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "json": json, "timeout": timeout})
        if self.exc:
            raise self.exc
        return self.reply


class BrowserToolTest(unittest.TestCase):
    def setUp(self):
        import app.browser_tool as mod

        self.mod = mod
        self.real = mod.requests
        self.fake = FakeRequests(
            FakeReply(
                200,
                "<html><head><title>Example Domain</title></head>"
                "<body><script>bad()</script><h1>Hi</h1><p>Body text</p></body></html>",
            )
        )
        mod.requests = self.fake

    def tearDown(self):
        self.mod.requests = self.real

    def test_fetch_returns_title_and_text(self):
        out = Browserless("tok").fetch("example.com")
        self.assertIn("title: Example Domain", out)
        self.assertIn("Body text", out)
        self.assertNotIn("bad()", out)
        call = self.fake.calls[0]
        self.assertEqual(call["params"], {"token": "tok"})
        self.assertEqual(call["json"], {"url": "https://example.com"})

    def test_fetch_passes_wait_selector(self):
        Browserless("tok", timeout=30).fetch("https://a.test", "main")
        self.assertEqual(self.fake.calls[0]["json"]["waitForSelector"]["selector"], "main")

    def test_bad_token_is_a_sentence(self):
        self.mod.requests = FakeRequests(FakeReply(401, ""))
        with self.assertRaises(BrowserError) as ctx:
            Browserless("bad").fetch("https://a.test")
        self.assertIn("rejected the token", str(ctx.exception))

    def test_timeout_is_a_sentence(self):
        import requests

        self.mod.requests = FakeRequests(exc=requests.Timeout())
        with self.assertRaises(BrowserError) as ctx:
            Browserless("tok").fetch("https://a.test")
        self.assertIn("did not finish loading", str(ctx.exception))

    def test_empty_page_is_a_sentence(self):
        self.mod.requests = FakeRequests(FakeReply(200, "   "))
        with self.assertRaises(BrowserError):
            Browserless("tok").fetch("https://a.test")

    def test_helpers(self):
        self.assertEqual(_title("<title> A  B </title>"), "A B")
        self.assertEqual(_strip_tags("<p>one</p><p>two</p>").splitlines(), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
