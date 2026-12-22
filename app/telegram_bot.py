"""Telegram front end: long polling, so it needs no public URL and no webhook.

Authorization fails closed. The bot knows exactly one owner: the numeric id in
TELEGRAM_OWNER_ID. With no owner id it refuses to start at all, and it never
hands ownership to whoever happens to message it first. A stranger who finds the
bot gets their own id back so the real owner can add it, and nothing else.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

import requests

MAX_MESSAGE = 4000  # Telegram's hard limit is 4096; leave room.
STRANGER_REPLY = (
    "⛔ This bot is private.\n\n"
    "Your Telegram id is {user_id}. If you are the owner, put it in "
    "TELEGRAM_OWNER_ID in .env and restart the bot."
)


def chunk_text(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    """Split a long answer into Telegram-sized pieces, preferring line breaks."""
    text = (text or "").strip()
    if not text:
        return ["(empty reply)"]
    pieces: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        pieces.append(text)
    return pieces


class TelegramBot:
    def __init__(
        self,
        token: str,
        respond: Callable[[int, str], str],
        owner_id: int | None,
        allowed_user_ids: frozenset[int] | None = None,
        api_base: str = "https://api.telegram.org",
        poll_timeout: int = 30,
        attachments: object | None = None,
    ) -> None:
        if not owner_id:
            raise ValueError(
                "TELEGRAM_OWNER_ID is required: the bot refuses to run without a known owner"
            )
        self.token = token
        self.respond = respond
        self.owner_id = int(owner_id)
        self.allowed_user_ids = {self.owner_id} | {int(i) for i in (allowed_user_ids or ())}
        self.api_base = api_base.rstrip("/")
        self.poll_timeout = poll_timeout
        self.attachments = attachments
        self._queue: queue.Queue = queue.Queue()

    # ------------------------------------------------------------------ owner
    def is_allowed(self, user_id: int) -> bool:
        """Only the configured owner (and anyone he explicitly adds) gets in."""
        return int(user_id) in self.allowed_user_ids

    # ------------------------------------------------------------------- api
    def _api(self, method: str, **params) -> dict:
        url = f"{self.api_base}/bot{self.token}/{method}"
        try:
            resp = requests.post(url, json=params, timeout=self.poll_timeout + 15)
        except requests.RequestException as exc:
            return {"ok": False, "description": f"network error: {exc}"}
        try:
            return resp.json()
        except ValueError:
            return {"ok": False, "description": f"non-JSON from Telegram: {resp.text[:200]}"}

    def send_message(self, chat_id: int, text: str) -> None:
        for piece in chunk_text(text):
            self._api("sendMessage", chat_id=chat_id, text=piece, disable_web_page_preview=True)

    def _typing(self, chat_id: int) -> None:
        self._api("sendChatAction", chat_id=chat_id, action="typing")

    # ---------------------------------------------------------------- updates
    def get_updates(self, offset: int | None = None) -> list[dict]:
        params = {"timeout": self.poll_timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        data = self._api("getUpdates", **params)
        if not data.get("ok"):
            raise RuntimeError(data.get("description") or "getUpdates failed")
        return data.get("result") or []

    def handle_update(self, update: dict) -> None:
        """Handle one Telegram update end to end (also the unit-test entry point)."""
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")
        if chat_id is None or user_id is None:
            return

        if not self.is_allowed(user_id):
            self.send_message(chat_id, STRANGER_REPLY.format(user_id=user_id))
            return

        text = (message.get("text") or "").strip()
        if not text:
            prompt = ""
            if self.attachments is not None:
                try:
                    prompt = self.attachments.handle(message)  # type: ignore[attr-defined]
                except Exception:  # a bad file must not break the bot
                    prompt = ""
            if prompt:
                self._typing(chat_id)
                self.send_message(chat_id, self.respond(chat_id, prompt))
                return
            self.send_message(chat_id, "I can only read text messages for now.")
            return

        command = text.split()[0].lower() if text.startswith("/") else ""
        if command in ("/start", "/help"):
            self.send_message(
                chat_id,
                "👋 أنا الأجنت بتاعك. ابعتلي أي طلب وأنا أنفذه بالأدوات اللي عندي "
                "(ملفات، ويب، وشل لو مفعّل).\n\n"
                "/new مسح المحادثة\n"
                "/whoami ايدي حسابك\n"
                "/help المساعدة",
            )
            return
        if command == "/whoami":
            self.send_message(chat_id, f"user id: {user_id}\nchat id: {chat_id}")
            return
        if command == "/new":
            self.respond(chat_id, "__reset__")
            self.send_message(chat_id, "🧹 بدأنا من جديد.")
            return

        self._typing(chat_id)
        try:
            answer = self.respond(chat_id, text)
        except Exception as exc:  # never leave the user without an answer
            answer = f"⚠️ error: {type(exc).__name__}: {exc}"
        self.send_message(chat_id, answer)

    # ------------------------------------------------------------------ loops
    def _worker(self) -> None:
        while True:
            update = self._queue.get()
            try:
                self.handle_update(update)
            except Exception:
                pass
            finally:
                self._queue.task_done()

    def run_forever(self, max_idle_errors: int = 0) -> None:
        threading.Thread(target=self._worker, daemon=True).start()
        offset: int | None = None
        errors = 0
        while True:
            try:
                updates = self.get_updates(offset)
                errors = 0
            except Exception as exc:
                errors += 1
                if max_idle_errors and errors >= max_idle_errors:
                    raise
                time.sleep(min(2 * errors, 30))
                continue
            for update in updates:
                offset = int(update.get("update_id", 0)) + 1
                self._queue.put(update)

    def poll_once(self) -> int:
        """One poll, handled inline, used by the tests."""
        updates = self.get_updates(None)
        for update in updates:
            self.handle_update(update)
        return len(updates)
