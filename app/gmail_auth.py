"""The one Gmail consent exchange.

Google only issues a refresh token to a consent screen a person taps, so the
app cannot mint one by itself. This builds that consent link and exchanges
the code Google hands back for the refresh token the Gmail tools use.
"""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import urlencode

import requests

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
)
SETTING_KEY = "gmail_refresh_token"
TIMEOUT = 20


class GmailAuthError(Exception):
    pass


def state_for(secret: str) -> str:
    """A short, stable value Google echoes back, so a stranger's code is refused."""
    secret = (secret or "").strip()
    if not secret:
        return ""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]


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
    token = str(payload.get("refresh_token") or "").strip()
    if not token:
        raise GmailAuthError("google did not send a refresh token")
    return token


class GmailConsent:
    """What the web route needs: is it configured, the link, and taking a code."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        store=None,
        authorize_endpoint: str = AUTHORIZE_URL,
        token_url: str = TOKEN_URL,
        post=requests.post,
        state: str = "",
    ) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.redirect_uri = (redirect_uri or "").strip()
        self.store = store
        self.authorize_endpoint = authorize_endpoint
        self.token_url = token_url
        self.post = post
        self.state = (state or "").strip()

    @property
    def ready(self) -> bool:
        return bool(
            self.client_id and self.client_secret and self.redirect_uri and self.store
        )

    def url(self) -> str:
        return authorize_url(
            self.client_id, self.redirect_uri, self.state, self.authorize_endpoint
        )

    def accepts_state(self, given: str) -> bool:
        """Google echoes the state back; a stranger's code does not know it."""
        if not self.state:
            return True
        return hmac.compare_digest(str(given or ""), self.state)

    def handle(self, code: str) -> None:
        token = exchange_code(
            code,
            self.client_id,
            self.client_secret,
            self.redirect_uri,
            token_url=self.token_url,
            post=self.post,
        )
        self.store.set(SETTING_KEY, token)
