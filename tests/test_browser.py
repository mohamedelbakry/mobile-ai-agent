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




class LocalBrowserTest(unittest.TestCase):
    """The browser on the machine, and the fallback when it is not there."""

    def test_no_binary_means_the_remote_one_is_used(self):
        import app.browser_tool as mod

        calls = []

        class FakeRemote:
            def fetch(self, url, wait_for=""):
                calls.append(url)
                return "title: remote\nurl: x\n\nhello"

        real = mod.find_chromium
        mod.find_chromium = lambda: ""
        try:
            browser = mod.Browser("token")
        finally:
            mod.find_chromium = real
        browser.local = mod.LocalChromium(binary="")
        browser.local.binary = ""
        browser.remote = FakeRemote()
        out = browser.fetch("example.com")
        self.assertIn("remote", out)
        self.assertEqual(calls, ["example.com"])

    def test_a_local_binary_is_preferred_and_parsed(self):
        import app.browser_tool as mod

        html = "<html><head><title>Local Page</title></head><body><p>hello there</p></body></html>"
        local = mod.LocalChromium(binary="/usr/bin/fake-chrome")

        class Done:
            stdout = html
            stderr = ""
            returncode = 0

        real_run = mod.subprocess.run
        seen = {}

        def fake_run(command, **kwargs):
            seen["command"] = command
            return Done()

        mod.subprocess.run = fake_run
        try:
            out = local.fetch("https://example.com")
        finally:
            mod.subprocess.run = real_run
        self.assertIn("title: Local Page", out)
        self.assertIn("hello there", out)
        self.assertIn("--dump-dom", seen["command"])
        self.assertIn("--virtual-time-budget=8000", seen["command"])

    def test_a_broken_local_browser_falls_back_to_the_remote(self):
        import app.browser_tool as mod

        class BrokenLocal:
            def available(self):
                return True

            def fetch(self, url, wait_for=""):
                raise mod.BrowserError("local exploded")

        class GoodRemote:
            def fetch(self, url, wait_for=""):
                return "title: remote\nurl: x\n\nfine"

        browser = mod.Browser("token")
        browser.local = BrokenLocal()
        browser.remote = GoodRemote()
        self.assertIn("remote", browser.fetch("example.com"))

    def test_nothing_available_is_one_clear_error(self):
        import app.browser_tool as mod

        browser = mod.Browser("")
        browser.local = mod.LocalChromium(binary="")
        browser.local.binary = ""
        with self.assertRaises(mod.BrowserError) as ctx:
            browser.fetch("example.com")
        self.assertIn("no browser is available", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
