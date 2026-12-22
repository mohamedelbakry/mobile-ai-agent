"""Read-only Gmail tools.

The owner supplies an OAuth client id, client secret and a refresh token. The
refresh token is exchanged for a short-lived access token, which is cached in
memory only. Nothing here sends, drafts, labels or deletes: search and read.
"""

from __future__ import annotations

import base64
import time

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TIMEOUT = 20
MAX_BODY_CHARS = 6000


class GmailError(Exception):
    pass


class Gmail:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        token_url: str = TOKEN_URL,
        api_base: str = API,
        timeout: int = TIMEOUT,
    ) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.refresh_token = (refresh_token or "").strip()
        self.token_url = token_url
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self._token = ""
        self._expires_at = 0.0

    # ------------------------------------------------------------------ auth
    def access_token(self) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        try:
            reply = requests.post(
                self.token_url,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GmailError(f"network error: {type(exc).__name__}") from exc
        if reply.status_code >= 400:
            raise GmailError(
                f"token refresh failed ({reply.status_code}). "
                "The refresh token may be revoked or the client id wrong."
            )
        data = reply.json()
        token = data.get("access_token") or ""
        if not token:
            raise GmailError("token refresh returned no access_token")
        self._token = token
        self._expires_at = time.time() + float(data.get("expires_in") or 3500)
        return token

    def _get(self, path: str, params: dict | None = None) -> dict:
        try:
            reply = requests.get(
                f"{self.api_base}{path}",
                headers={"Authorization": f"Bearer {self.access_token()}"},
                params=params,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GmailError(f"network error: {type(exc).__name__}") from exc
        if reply.status_code == 401:
            raise GmailError("Gmail rejected the token (401). Re-authorise the account.")
        if reply.status_code == 403:
            raise GmailError("Gmail refused (403): missing scope or quota.")
        if reply.status_code >= 400:
            raise GmailError(f"Gmail returned {reply.status_code}")
        return reply.json()

    # ------------------------------------------------------------------ tools
    @staticmethod
    def _header(payload: dict, name: str) -> str:
        for item in payload.get("headers") or []:
            if str(item.get("name", "")).lower() == name.lower():
                return str(item.get("value") or "")
        return ""

    def search(self, query: str, limit: int = 5) -> str:
        data = self._get(
            "/messages",
            {"q": query, "maxResults": max(1, min(20, int(limit)))},
        )
        messages = data.get("messages") or []
        if not messages:
            return f"no messages match: {query}"
        lines = []
        for item in messages:
            meta = self._get(
                f"/messages/{item['id']}",
                {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
            )
            payload = meta.get("payload") or {}
            lines.append(
                f"{item['id']} | {self._header(payload, 'Date')[:31]}"
                f" | {self._header(payload, 'From')[:60]}"
                f" | {self._header(payload, 'Subject')[:90]}"
            )
        return "\n".join(lines)

    def read(self, message_id: str) -> str:
        data = self._get(f"/messages/{message_id}", {"format": "full"})
        payload = data.get("payload") or {}
        body = self._body_text(payload)
        if len(body) > MAX_BODY_CHARS:
            body = body[:MAX_BODY_CHARS] + "\n... (truncated)"
        return (
            f"From: {self._header(payload, 'From')}\n"
            f"To: {self._header(payload, 'To')}\n"
            f"Date: {self._header(payload, 'Date')}\n"
            f"Subject: {self._header(payload, 'Subject')}\n\n{body}"
        )

    @classmethod
    def _body_text(cls, payload: dict) -> str:
        """Plain text out of a MIME tree, without pulling in a mail library."""
        mime = payload.get("mimeType") or ""
        body = payload.get("body") or {}
        data = body.get("data")
        if data and mime.startswith("text/plain"):
            return cls._decode(data)
        if data and mime.startswith("text/html"):
            return cls._strip_tags(cls._decode(data))
        parts = payload.get("parts") or []
        plain = ""
        html = ""
        for part in parts:
            text = cls._body_text(part)
            if not text:
                continue
            if (part.get("mimeType") or "").startswith("text/html"):
                html = html or text
            else:
                plain = plain or text
        return plain or html

    @staticmethod
    def _decode(data: str) -> str:
        padded = data + "=" * (-len(data) % 4)
        try:
            return base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _strip_tags(html: str) -> str:
        import re

        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        return re.sub(r"[ \t]+", " ", text).strip()


def probe(client_id: str, client_secret: str, refresh_token: str) -> str:
    """One log line proving the credentials work, with no message content.

    Run at startup on a host: if the refresh token or the client is wrong the
    owner sees it in the log instead of finding out from a failed search later.
    """
    gmail = Gmail(client_id, client_secret, refresh_token)
    try:
        data = gmail._get("/messages", {"q": "in:inbox", "maxResults": 1})
    except GmailError as exc:
        return f"failed: {exc}"
    estimate = data.get("resultSizeEstimate")
    if estimate is None:
        estimate = len(data.get("messages") or [])
    return f"ok (inbox has about {estimate} messages)"


def add_gmail_tools(
    tools,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    token_url: str = TOKEN_URL,
    api_base: str = API,
) -> None:
    """Register the read-only Gmail tools on a Tools registry."""
    from .tools import Tool, _obj

    mail = Gmail(client_id, client_secret, refresh_token, token_url=token_url, api_base=api_base)
    tools.add(
        Tool(
            "gmail_search",
            "Search the owner's Gmail (read-only). Same query syntax as Gmail: "
            "from:, to:, subject:, newer_than:7d, is:unread, has:attachment.",
            _obj(
                {
                    "query": {"type": "string", "description": "Gmail search query"},
                    "limit": {"type": "integer", "description": "How many (default 5)"},
                },
                ["query"],
            ),
            lambda query, limit=5: mail.search(query, limit),
        )
    )
    tools.add(
        Tool(
            "gmail_read",
            "Read one email in full by its id (get ids from gmail_search).",
            _obj({"message_id": {"type": "string", "description": "Message id"}}, ["message_id"]),
            lambda message_id: mail.read(message_id),
        )
    )
