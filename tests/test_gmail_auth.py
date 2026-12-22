"""The consent exchange, with Google faked.

What matters here: the link carries the right parameters, the code is traded
for a refresh token, a bad answer is refused instead of stored, and the token
lands in the settings table where the config looks for it.
"""

import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.gmail_auth import (
    GmailAuthError,
    GmailConsent,
    SETTING_KEY,
    authorize_url,
    exchange_code,
    state_for,
)
from app.settings_store import SettingsStore
from app.store import open_db


class FakeReply:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakePost:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, url, data=None, timeout=None):
        self.calls.append({"url": url, "data": dict(data or {})})
        return self.reply


class AuthorizeUrlTest(unittest.TestCase):
    def test_carries_everything_google_needs(self):
        url = authorize_url("cid", "https://example.test/cb")
        query = parse_qs(urlparse(url).query)
        self.assertEqual(query["client_id"], ["cid"])
        self.assertEqual(query["redirect_uri"], ["https://example.test/cb"])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["prompt"], ["consent"])
        scope = query["scope"][0]
        self.assertIn("gmail.readonly", scope)
        self.assertIn("gmail.send", scope)

    def test_state_is_optional(self):
        self.assertNotIn("state", parse_qs(urlparse(authorize_url("c", "r")).query))
        self.assertEqual(
            parse_qs(urlparse(authorize_url("c", "r", "abc")).query)["state"], ["abc"]
        )


class ExchangeTest(unittest.TestCase):
    def test_returns_the_refresh_token(self):
        post = FakePost(FakeReply(payload={"refresh_token": "rt-1"}))
        token = exchange_code("code-1", "cid", "secret", "https://x/cb", post=post)
        self.assertEqual(token, "rt-1")
        sent = post.calls[0]
        self.assertEqual(sent["data"]["grant_type"], "authorization_code")
        self.assertEqual(sent["data"]["code"], "code-1")
        self.assertEqual(sent["data"]["redirect_uri"], "https://x/cb")

    def test_empty_code_is_refused(self):
        post = FakePost(FakeReply(payload={"refresh_token": "rt-1"}))
        with self.assertRaises(GmailAuthError):
            exchange_code("   ", "cid", "secret", "https://x/cb", post=post)
        self.assertEqual(post.calls, [])

    def test_google_error_is_refused(self):
        post = FakePost(FakeReply(status=400, text='{"error":"invalid_grant"}'))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_missing_refresh_token_is_refused(self):
        post = FakePost(FakeReply(payload={"access_token": "at"}))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_non_json_answer_is_refused(self):
        post = FakePost(FakeReply(payload=None))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)


class SettingsStoreTest(unittest.TestCase):
    def test_round_trip_and_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            self.assertEqual(store.get("nope"), "")
            store.set(SETTING_KEY, "rt-1")
            self.assertEqual(store.get(SETTING_KEY), "rt-1")
            store.set(SETTING_KEY, "rt-2")
            self.assertEqual(store.get(SETTING_KEY), "rt-2")


class ConsentTest(unittest.TestCase):
    def test_not_ready_without_a_store(self):
        self.assertFalse(GmailConsent("cid", "secret", "https://x/cb").ready)
        self.assertFalse(GmailConsent("", "", "", None).ready)

    def test_handle_stores_the_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent = GmailConsent(
                "cid",
                "secret",
                "https://x/cb",
                store,
                post=FakePost(FakeReply(payload={"refresh_token": "rt-9"})),
            )
            self.assertTrue(consent.ready)
            consent.handle("code")
            self.assertEqual(store.get(SETTING_KEY), "rt-9")

    def test_handle_does_not_store_a_bad_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent = GmailConsent(
                "cid", "secret", "https://x/cb", store,
                post=FakePost(FakeReply(status=500, text="boom")),
            )
            with self.assertRaises(GmailAuthError):
                consent.handle("code")
            self.assertEqual(store.get(SETTING_KEY), "")


class StateTest(unittest.TestCase):
    def test_state_is_stable_and_short(self):
        first = state_for("master-key")
        self.assertEqual(first, state_for("master-key"))
        self.assertEqual(len(first), 16)
        self.assertNotEqual(first, state_for("other-key"))
        self.assertEqual(state_for(""), "")

    def test_a_consent_with_state_refuses_a_stranger(self):
        consent = GmailConsent("cid", "secret", "https://x/cb", None, state="abc")
        self.assertTrue(consent.accepts_state("abc"))
        self.assertFalse(consent.accepts_state("zzz"))
        self.assertFalse(consent.accepts_state(""))

    def test_without_state_any_code_is_accepted(self):
        self.assertTrue(GmailConsent("cid", "secret", "https://x/cb").accepts_state(""))

    def test_url_carries_the_state(self):
        consent = GmailConsent("cid", "secret", "https://x/cb", None, state="abc")
        self.assertIn("state=abc", consent.url())

    def test_ready_needs_a_redirect_uri(self):
        class Store:
            def set(self, *_a):
                pass

        self.assertFalse(GmailConsent("cid", "secret", "", Store()).ready)
        self.assertTrue(GmailConsent("cid", "secret", "https://x/cb", Store()).ready)


if __name__ == "__main__":
    unittest.main()
