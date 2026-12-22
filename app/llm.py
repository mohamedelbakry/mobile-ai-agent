"""A tiny OpenAI-compatible chat client with tool calling and retries.

Works with Groq, Gemini (OpenAI compatibility), OpenRouter, Pollinations and any
other endpoint that speaks POST {base_url}/chat/completions. No SDK, so there is
nothing to break when a vendor ships a new library version.
"""

from __future__ import annotations

import json
import re
import time

import requests

RETRY_AFTER_RE = re.compile(r"[Rr]etry after (\d+)\s*s")
RETRY_STATUS = {402, 408, 409, 429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    """The model call failed in a way the caller should surface to the user."""


class LLM:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: int = 120,
        retries: int = 3,
        temperature: float = 0.3,
        native_tools: bool = True,
        chat_path: str = "/chat/completions",
        send_temperature: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.retries = max(1, retries)
        self.temperature = temperature
        self.native_tools = native_tools
        self.chat_path = chat_path or "/chat/completions"
        self._send_temperature = send_temperature

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _payload(self, messages: list[dict], tools: list[dict] | None) -> dict:
        payload: dict = {"model": self.model, "messages": messages}
        if self._send_temperature:
            payload["temperature"] = self.temperature
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Return the assistant message dict: {'content': str, 'tool_calls': [...]}."""
        url = f"{self.base_url}{self.chat_path}"
        if not self.native_tools:
            tools = None
        last_error = "no attempt made"
        corrections = 0
        for attempt in range(self.retries):
            try:
                resp = requests.post(
                    url,
                    headers=self._headers(),
                    json=self._payload(messages, tools),
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_error = f"network error: {exc}"
                time.sleep(min(2 ** attempt, 8))
                continue

            if resp.status_code == 400 and "temperature" in resp.text and self._send_temperature:
                # Some reasoning models reject temperature: retry once without it.
                self._send_temperature = False
                last_error = "retrying without temperature"
                continue

            if resp.status_code == 400 and "tool_use_failed" in (resp.text or ""):
                # The model invented a tool name. Tell it the real list and retry
                # instead of handing the owner a raw provider error.
                if corrections < 2 and tools:
                    corrections += 1
                    names = ", ".join(
                        (t.get("function") or {}).get("name", "") for t in tools
                    )
                    messages = list(messages) + [
                        {
                            "role": "system",
                            "content": (
                                "There is no tool called that. The only tools that exist "
                                f"are: {names}. Call one of those now, with its real name."
                            ),
                        }
                    ]
                    last_error = "model tried an unknown tool; retrying with the valid list"
                    continue

            if resp.status_code in RETRY_STATUS:
                last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                wait = min(2 ** attempt, 8)
                retry_after = resp.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    wait = min(int(retry_after), 60)
                else:
                    # Free tiers say so in the body: "Retry after 42s".
                    found = RETRY_AFTER_RE.search(resp.text or "")
                    if found:
                        wait = min(int(found.group(1)) + 1, 60)
                time.sleep(wait)
                continue

            if resp.status_code >= 400:
                raise LLMError(f"HTTP {resp.status_code}: {resp.text[:500]}")

            try:
                data = resp.json()
            except ValueError:
                raise LLMError(f"model returned non-JSON: {resp.text[:300]}")

            choices = data.get("choices") or []
            if not choices:
                raise LLMError(f"model returned no choices: {json.dumps(data)[:300]}")
            message = choices[0].get("message") or {}
            return {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": message.get("tool_calls") or [],
            }

        raise LLMError(f"gave up after {self.retries} attempts: {last_error}")
