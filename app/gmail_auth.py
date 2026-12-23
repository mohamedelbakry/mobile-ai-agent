"""The one Gmail consent exchange.

Google only issues a refresh token to a consent screen a person taps, so the
app cannot mint one by itself. This builds that consent link and trades the
code Google hands back for the refresh token the Gmail tools use.

The link is not a bearer token: /gmail/auth/start only answers the owner, the
state it hands to Google is random, single-use and expires in ten minutes, and
the account that comes back must be the owner's own before anything is stored.
"""

from __future__ import annotations

import secrets
import time
from urllib.parse import urlencode

import requests

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
)
SETTING_KEY = "gmail_refresh_token"
STATE_PREFIX = "gmail_state:"
STATE_TTL = 600  # ten minutes to finish a consent screen
TIMEOUT = 20


class GmailAuthError(Exception):
    pass


def new_state() -> str:
    return secrets.token_urlsafe(24)


def authorize_url(
    client_id: str,
    redirect_uri: str,
    state: str = "",
    authorize_endpoint: str = AUTHORIZE_URL,
) -> str:
    params = {
        "client_id": (client_id or "").strip(),
        "redirect_uri": (redirect_uri or "").strip(),
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
    if state:
        params["state"] = state
    return f"{authorize_endpoint}?{urlencode(params)}"


def exchange_tokens(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    token_url: str = TOKEN_URL,
    timeout: int = TIMEOUT,
    post=requests.post,
) -> dict:
    """Trade the code for tokens. Returns the payload or raises."""
    code = (code or "").strip()
    if not code:
        raise GmailAuthError("no code")
    try:
        reply = post(
            token_url,
            data={
                "code": code,
                "client_id": (client_id or "").strip(),
                "client_secret": (client_secret or "").strip(),
                "redirect_uri": (redirect_uri or "").strip(),
                "grant_type": "authorization_code",
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GmailAuthError(f"network error: {type(exc).__name__}") from exc
    if reply.status_code >= 400:
        raise GmailAuthError(f"google said {reply.status_code}: {reply.text[:160]}")
    try:
        payload = reply.json()
    except ValueError as exc:
        raise GmailAuthError("google answered something that was not JSON") from exc
    if not str(payload.get("refresh_token") or "").strip():
        raise GmailAuthError("google did not send a refresh token")
    if not str(payload.get("access_token") or "").strip():
        raise GmailAuthError("google did not send an access token")
    return payload


def exchange_code(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    token_url: str = TOKEN_URL,
    timeout: int = TIMEOUT,
    post=requests.post,
) -> str:
    """Trade the code for a refresh token. Returns the token or raises."""
    payload = exchange_tokens(
        code,
        client_id,
        client_secret,
        redirect_uri,
        token_url=token_url,
        timeout=timeout,
        post=post,
    )
    return str(payload["refresh_token"]).strip()


def account_email(
    access_token: str,
    userinfo_url: str = USERINFO_URL,
    timeout: int = TIMEOUT,
    get=requests.get,
) -> str:
    """Which Google account just consented."""
    token = (access_token or "").strip()
    if not token:
        raise GmailAuthError("no access token to identify the account")
    try:
        reply = get(
            userinfo_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GmailAuthError(f"network error: {type(exc).__name__}") from exc
    if reply.status_code >= 400:
        raise GmailAuthError(f"google said {reply.status_code} for the account")
    try:
        payload = reply.json()
    except ValueError as exc:
        raise GmailAuthError("google answered something that was not JSON") from exc
    email = str(payload.get("email") or "").strip()
    if not email:
        raise GmailAuthError("google did not say which account consented")
    return email


class GmailConsent:
    """Start a consent for the owner, then take the code exactly once."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        store=None,
        owner_email: str = "",
        state_ttl: int = STATE_TTL,
        authorize_endpoint: str = AUTHORIZE_URL,
        token_url: str = TOKEN_URL,
        userinfo_url: str = USERINFO_URL,
        post=requests.post,
        get=requests.get,
        clock=time.time,
    ) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.redirect_uri = (redirect_uri or "").strip()
        self.store = store
        self.owner_email = (owner_email or "").strip().lower()
        self.state_ttl = int(state_ttl)
        self.authorize_endpoint = authorize_endpoint
        self.token_url = token_url
        self.userinfo_url = userinfo_url
        self.post = post
        self.get = get
        self.clock = clock

    @property
    def ready(self) -> bool:
        return bool(
            self.client_id
            and self.client_secret
            and self.redirect_uri
            and self.store
            and self.owner_email
        )

    def start(self) -> str:
        """Mint a single-use state and remember it for a few minutes."""
        if not self.ready:
            raise GmailAuthError("the consent link is not configured")
        state = new_state()
        self.store.set(STATE_PREFIX + state, str(int(self.clock()) + self.state_ttl))
        return state

    def url(self, state: str = "") -> str:
        return authorize_url(
            self.client_id, self.redirect_uri, state, self.authorize_endpoint
        )

    def _claim(self, state: str) -> None:
        """One state, one use, before the clock runs out."""
        state = (state or "").strip()
        if not state:
            raise GmailAuthError("that link did not come from here")
        key = STATE_PREFIX + state
        record = self.store.get(key)
        if not record:
            raise GmailAuthError("that link did not come from here")
        if record == "used":
            raise GmailAuthError("that link was already used")
        try:
            expires_at = int(record)
        except ValueError as exc:
            raise GmailAuthError("that link did not come from here") from exc
        if self.clock() > expires_at:
            raise GmailAuthError("that link expired, start again")
        self.store.set(key, "used")

    def finish(self, code: str, state: str) -> str:
        """Take the code once, check the account, then store the token."""
        if not self.ready:
            raise GmailAuthError("the consent link is not configured")
        self._claim(state)
        tokens = exchange_tokens(
            code,
            self.client_id,
            self.client_secret,
            self.redirect_uri,
            token_url=self.token_url,
            post=self.post,
        )
        who = account_email(
            tokens.get("access_token", ""),
            userinfo_url=self.userinfo_url,
            get=self.get,
        )
        if who.lower() != self.owner_email:
            raise GmailAuthError("that is not the owner's Google account")
        token = str(tokens["refresh_token"]).strip()
        self.store.set(SETTING_KEY, token)
        return token
