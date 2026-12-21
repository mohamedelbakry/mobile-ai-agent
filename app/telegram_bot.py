"""Telegram front end: long polling, so it needs no public URL and no webhook.

The bot is the phone interface: he messages it, it runs the agent loop, it
answers in the same chat. Long polling means it works behind any NAT, on a free
container, on a phone in Termux, or on a home machine.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Callable

import requests

MAX_MESSAGE = 4000  # Telegram's hard limit is 4096; leave room.
TYPING_EVERY = 4.5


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
        data_dir: str | Path = "./data",
        allowed_user_ids: frozenset[int] | None = None,
        api_base: str = "https://api.telegram.org",
        poll_timeout: int = 30,
    ) -> None:
        self.token = token
        self.respond = respond
        self.api_base = api_base.rstrip("/")
        self.poll_timeout = poll_timeout
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.owner_file = self.data_dir / "owner.json"
        self.allowed_user_ids = set(allowed_user_ids or ())
        self._load_owner()
        self._queue: queue.Queue = queue.Queue()

    # ------------------------------------------------------------------ owner
    def _load_owner(self) -> None:
        if self.allowed_user_ids or not self.owner_file.is_file():
            return
        try:
            data = json.loads(self.owner_file.read_text(encoding="utf-8"))
            ids = data.get("allowed_user_ids") or []
            self.allowed_user_ids = {int(i) for i in ids}
        except (ValueError, TypeError, OSError):
            pass

    def _save_owner(self) -> None:
        try:
            self.owner_file.write_text(
                json.dumps({"allowed_user_ids": sorted(self.allowed_user_ids)}, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def is_allowed(self, user_id: int, chat_id: int) -> bool:
        """Empty allowlist = bind to the first person who talks to the bot."""
        if not self.allowed_user_ids:
            self.allowed_user_ids.add(int(user_id))
            self._save_owner()
            return True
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

        if not self.is_allowed(user_id, chat_id):
            self.send_message(
                chat_id,
                "⛔ This agent belongs to someone else. Your id: "
                f"{user_id} (not allowed).",
            )
            return

        text = (message.get("text") or "").strip()
        if not text:
            self.send_message(chat_id, "I can only read text messages for now.")
            return

        command = text.split()[0].lower() if text.startswith("/") else ""
        if command in ("/start", "/help"):
            self.send_message(
                chat_id,
                "👋 أنا الأجنت بتاعك. ابعتلي أي طلب وأنا أنفذه في البيئة بتاعتي "
                "(شل، ملفات، ويب).\n\n"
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
        """One non-blocking-ish poll, used by the smoke test."""
        updates = self.get_updates(None)
        for update in updates:
            self.handle_update(update)
        return len(updates)
