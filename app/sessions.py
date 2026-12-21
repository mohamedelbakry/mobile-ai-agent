"""Per-chat conversation memory."""

from __future__ import annotations

from .agent import Agent

RESET = "__reset__"


class SessionStore:
    """One message history per chat, with a cap on how many chats are kept."""

    def __init__(self, agent: Agent, max_sessions: int = 50) -> None:
        self.agent = agent
        self.max_sessions = max(1, max_sessions)
        self._sessions: dict[str, list[dict]] = {}

    def history(self, key: object) -> list[dict]:
        return self._sessions.setdefault(str(key), [])

    def reset(self, key: object) -> None:
        self._sessions.pop(str(key), None)

    def respond(self, key: object, text: str) -> str:
        if (text or "").strip() == RESET:
            self.reset(key)
            return ""
        if len(self._sessions) > self.max_sessions:
            oldest = next(iter(self._sessions))
            self._sessions.pop(oldest, None)
        return self.agent.run(text, self.history(key))
