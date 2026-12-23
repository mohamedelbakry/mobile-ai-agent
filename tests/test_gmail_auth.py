"""The consent exchange, with Google faked.

What matters here: the link carries the right parameters, the state is random,
single-use and short-lived, the code is traded for a refresh token, a bad answer
is refused instead of stored, the account that consented must be the owner's,
and the token lands in the settings table where the config looks for it.
"""

import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.gmail_auth import (
    GmailAuthError,
    GmailConsent,
    SETTING_KEY,
    STATE_PREFIX,
    STATE_TTL,
    account_email,
    authorize_url,
    exchange_code,
    exchange_tokens,
    new_state,
)
from app.settings_store import SettingsStore
from app.store import open_db

OWNER = "owner@example.test"


class FakeReply:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeCall:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, url, data=None, timeout=None, headers=None):
        self.calls.append({"url": url, "data": dict(data or {}), "headers": dict(headers or {})})
        return self.reply


def tokens_reply(refresh="rt-1", access="at-1"):
    return FakeReply(payload={"refresh_token": refresh, "access_token": access})


def who_reply(email):
    return FakeReply(payload={"email": email})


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

    def test_state_is_random(self):
        self.assertNotEqual(new_state(), new_state())
        self.assertGreaterEqual(len(new_state()), 20)


class ExchangeTest(unittest.TestCase):
    def test_returns_the_refresh_token(self):
        post = FakeCall(tokens_reply())
        token = exchange_code("code-1", "cid", "secret", "https://x/cb", post=post)
        self.assertEqual(token, "rt-1")
        sent = post.calls[0]
        self.assertEqual(sent["data"]["grant_type"], "authorization_code")
        self.assertEqual(sent["data"]["code"], "code-1")
        self.assertEqual(sent["data"]["redirect_uri"], "https://x/cb")

    def test_empty_code_is_refused(self):
        post = FakeCall(tokens_reply())
        with self.assertRaises(GmailAuthError):
            exchange_code("   ", "cid", "secret", "https://x/cb", post=post)
        self.assertEqual(post.calls, [])

    def test_google_error_is_refused(self):
        post = FakeCall(FakeReply(status=400, text='{"error":"invalid_grant"}'))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_missing_refresh_token_is_refused(self):
        post = FakeCall(FakeReply(payload={"access_token": "at"}))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_missing_access_token_is_refused(self):
        post = FakeCall(FakeReply(payload={"refresh_token": "rt"}))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_non_json_answer_is_refused(self):
        post = FakeCall(FakeReply(payload=None))
        with self.assertRaises(GmailAuthError):
            exchange_code("code", "cid", "secret", "https://x/cb", post=post)

    def test_tokens_are_returned_whole(self):
        post = FakeCall(tokens_reply("rt-9", "at-9"))
        payload = exchange_tokens("code", "cid", "secret", "https://x/cb", post=post)
        self.assertEqual(payload["refresh_token"], "rt-9")
        self.assertEqual(payload["access_token"], "at-9")


class AccountTest(unittest.TestCase):
    def test_reads_the_email(self):
        get = FakeCall(who_reply(OWNER))
        self.assertEqual(account_email("at", get=get), OWNER)
        self.assertEqual(get.calls[0]["headers"]["Authorization"], "Bearer at")

    def test_no_token_is_refused(self):
        with self.assertRaises(GmailAuthError):
            account_email("", get=FakeCall(who_reply(OWNER)))

    def test_refused_by_google_is_an_error(self):
        with self.assertRaises(GmailAuthError):
            account_email("at", get=FakeCall(FakeReply(status=401)))

    def test_no_email_in_the_answer_is_an_error(self):
        with self.assertRaises(GmailAuthError):
            account_email("at", get=FakeCall(FakeReply(payload={})))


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
    def make(self, store, now=1000.0, email=OWNER, refresh="rt-9"):
        clock = {"t": now}
        consent = GmailConsent(
            "cid",
            "secret",
            "https://x/cb",
            store,
            owner_email=OWNER,
            post=FakeCall(tokens_reply(refresh)),
            get=FakeCall(who_reply(email)),
            clock=lambda: clock["t"],
        )
        return consent, clock

    def test_not_ready_without_the_pieces(self):
        self.assertFalse(GmailConsent("cid", "secret", "https://x/cb").ready)
        self.assertFalse(GmailConsent("", "", "", None).ready)
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            self.assertFalse(GmailConsent("cid", "secret", "https://x/cb", store).ready)
            self.assertTrue(
                GmailConsent("cid", "secret", "https://x/cb", store, owner_email=OWNER).ready
            )

    def test_start_stores_a_fresh_state_for_a_short_while(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store)
            state = consent.start()
            self.assertTrue(state)
            self.assertIn("state=" + state, consent.url(state))
            self.assertEqual(store.get(STATE_PREFIX + state), str(int(1000 + STATE_TTL)))

    def test_two_starts_never_share_a_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store)
            self.assertNotEqual(consent.start(), consent.start())

    def test_finish_stores_the_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store)
            state = consent.start()
            self.assertEqual(consent.finish("code", state), "rt-9")
            self.assertEqual(store.get(SETTING_KEY), "rt-9")

    def test_a_state_is_single_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store)
            state = consent.start()
            consent.finish("code", state)
            with self.assertRaises(GmailAuthError):
                consent.finish("code", state)

    def test_an_expired_state_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, clock = self.make(store)
            state = consent.start()
            clock["t"] = 1000 + STATE_TTL + 1
            with self.assertRaises(GmailAuthError):
                consent.finish("code", state)
            self.assertEqual(store.get(SETTING_KEY), "")

    def test_an_unknown_state_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store)
            with self.assertRaises(GmailAuthError):
                consent.finish("code", "made-up")
            with self.assertRaises(GmailAuthError):
                consent.finish("code", "")

    def test_another_persons_account_is_refused_and_nothing_stored(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent, _ = self.make(store, email="stranger@example.test")
            state = consent.start()
            with self.assertRaises(GmailAuthError):
                consent.finish("code", state)
            self.assertEqual(store.get(SETTING_KEY), "")

    def test_a_bad_google_answer_stores_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(open_db(Path(tmp) / "s.db"))
            consent = GmailConsent(
                "cid", "secret", "https://x/cb", store, owner_email=OWNER,
                post=FakeCall(FakeReply(status=500, text="boom")),
                get=FakeCall(who_reply(OWNER)),
            )
            state = consent.start()
            with self.assertRaises(GmailAuthError):
                consent.finish("code", state)
            self.assertEqual(store.get(SETTING_KEY), "")

    def test_a_state_from_another_service_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            mine = SettingsStore(open_db(Path(tmp) / "a.db"))
            theirs = SettingsStore(open_db(Path(tmp) / "b.db"))
            consent, _ = self.make(mine)
            other, _ = self.make(theirs)
            stranger_state = other.start()
            with self.assertRaises(GmailAuthError):
                consent.finish("code", stranger_state)


if __name__ == "__main__":
    unittest.main()


class LiveTokenTest(unittest.TestCase):
    """The token his consent minted must beat any leftover environment value."""

    class Store:
        def __init__(self, value=""):
            self.value = value

        def get(self, key):
            return self.value

    class Settings:
        def __init__(self, token=""):
            self.gmail_refresh_token = token

    def test_the_stored_token_wins_over_the_environment(self):
        from app.__main__ import live_gmail_token

        self.assertEqual(
            live_gmail_token(self.Settings("old-from-env"), self.Store("new-from-consent")),
            "new-from-consent",
        )

    def test_the_environment_is_used_only_when_nothing_is_stored(self):
        from app.__main__ import live_gmail_token

        self.assertEqual(
            live_gmail_token(self.Settings("old-from-env"), self.Store("")),
            "old-from-env",
        )
        self.assertEqual(live_gmail_token(self.Settings(""), self.Store("")), "")

    def test_a_missing_store_does_not_crash(self):
        from app.__main__ import live_gmail_token

        self.assertEqual(live_gmail_token(self.Settings("env"), None), "env")
