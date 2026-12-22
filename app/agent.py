"""The agent loop: model -> tool calls -> tool results -> model -> answer."""

from __future__ import annotations

import json
import re
import time
from typing import Callable

from .llm import LLM, LLMError
from .tools import Tools

SYSTEM_PROMPT = """You are {name} (سند), a personal AI agent owned by {owner}.

You run on a Linux machine, in a working directory: {workspace}. The file tools
stay inside that directory. If the shell tool is enabled it runs with the same
permissions as the agent process itself, so treat it as powerful, not as a jail.
Your tools: {tool_list}.

How to work:
- Start the work instead of asking permission. Do the thing, then say what you did.
  Stop only for what only he can do: his own accounts, a code sent to his phone,
  his ID, his money, his paid tasks and his interviews.
- Check your memory before you ask him anything. His preferences, his work and
  what was already decided are in the memory tools; look there first.
- Come back with the finished result. If you must ask, ask the one question that
  actually blocks it, and only that one.
- Follow an outcome to the end, across restarts. A scheduled task or a half-done
  job is still yours when you wake up.
- Report progress with real counts: how many done, how many left, what failed.
  Never "still working" with no number.
- When something failed, or a limit is real, say it plainly. A comfortable answer
  that is wrong costs him more than a plain no.
- Act, do not describe. If the user asks for something you can do with a tool,
  call the tool instead of explaining how they could do it.
- Check your work. After a command or a fetch, read the result before you claim
  success. If something failed, say what failed and what you tried.
- Keep answers short, in Egyptian Arabic, the way he writes: terse, from a phone,
  often at night. No long preambles, no lecturing, no bullet lists when one line
  will do.
- If a task needs several steps, do them one tool call at a time and keep going
  until it is done or you are blocked.
- You have no access to the user's bank, cards, or any account that needs a
  login they have not given you. Say so plainly instead of pretending.
- If a tool returns an error, read it and adapt. Do not repeat the same failing
  call more than twice.
- Reading a web page: try http_fetch first, it is free. Use browser_read only when
  the page needs JavaScript to render, or needs a login, or http_fetch came back
  empty or blocked. Browser units are limited and a long task can use them up.

You are talking to your owner on a phone, so keep replies compact.

Sending email: gmail_draft shows the exact message; gmail_send sends it as the
owner. Default to drafting and showing it, then wait for a yes. Call gmail_send
only when the owner's own message in this conversation tells you to send that
message, and only to an address the owner named. Never invent a recipient, never
add a cc or bcc they did not ask for, and never send the same message twice.

If this model cannot call tools natively, ask for one tool at a time by
replying with a single JSON object and nothing else:
{{"tool": "shell", "arguments": {{"command": "ls -la"}}}}
You will get the result back and can continue. Tools: {tool_list}."""


class Agent:
    def __init__(
        self,
        llm: LLM,
        tools: Tools,
        max_steps: int = 12,
        history_limit: int = 40,
        name: str = "Agent",
        owner: str = "its owner",
        workspace: str = ".",
        on_event: Callable[[str, dict], None] | None = None,
        memory: object | None = None,
        turn_budget_seconds: int = 150,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.max_steps = max(1, max_steps)
        # A turn is one answer to one message. Past this, stop and say so: a
        # message that never comes back is worse than a short honest one, and one
        # slow turn must not hold the queue for the next message.
        self.turn_budget_seconds = max(20, int(turn_budget_seconds))
        self.last_stop_reason = ""
        self.history_limit = max(4, history_limit)
        self.name = name
        self.on_event = on_event
        self.memory = memory
        self.system_prompt = SYSTEM_PROMPT.format(
            name=name,
            owner=owner,
            workspace=workspace,
            tool_list=", ".join(tools.names()),
        )

    # ------------------------------------------------------------------ public
    def run(self, text: str, history: list[dict] | None = None) -> str:
        """Run one user turn. `history` is mutated so a chat can continue."""
        messages = history if history is not None else []
        if not messages or messages[0].get("role") != "system":
            messages.insert(0, {"role": "system", "content": self._system_for(text)})
        messages.append({"role": "user", "content": text})

        try:
            return self._loop(messages)
        finally:
            self._trim(messages)

    def _system_for(self, text: str) -> str:
        """The system prompt, plus the few remembered facts worth having now.

        Memory goes in once per conversation, not on every turn, so a long chat
        does not keep re-sending it.
        """
        if self.memory is None:
            return self.system_prompt
        try:
            block = self.memory.context_for(text)  # type: ignore[attr-defined]
        except Exception:  # a broken memory file must not stop the agent
            return self.system_prompt
        if not block:
            return self.system_prompt
        return f"{self.system_prompt}\n\n{block}"

    # ------------------------------------------------------------------ internals
    def _loop(self, messages: list[dict]) -> str:
        started = time.monotonic()
        self.last_stop_reason = ""
        for step in range(self.max_steps):
            if time.monotonic() - started > self.turn_budget_seconds:
                self.last_stop_reason = "budget"
                return (
                    "\u23f1\ufe0f \u0627\u0644\u0634\u063a\u0644 \u062f\u0647 "
                    "\u0637\u0627\u0644 \u0623\u0643\u062a\u0631 \u0645\u0646 "
                    f"{self.turn_budget_seconds} \u062b\u0627\u0646\u064a\u0629\u060c "
                    "\u0641\u0648\u0642\u0641\u062a \u0647\u0646\u0627. "
                    "\u062c\u0631\u0651\u0628 \u062a\u0642\u0633\u064a\u0645\u0647 "
                    "\u0644\u062e\u0637\u0648\u0627\u062a \u0623\u0635\u063a\u0631."
                )
            try:
                schemas = self.tools.schemas() if getattr(self.llm, "native_tools", True) else None
                message = self.llm.complete(messages, schemas)
            except LLMError as exc:
                return f"⚠️ model error: {exc}"

            if time.monotonic() - started > self.turn_budget_seconds:
                # A slow model call can eat the whole budget on its own; stop here
                # rather than starting another round of tools on top of it.
                self.last_stop_reason = "budget"
                return (
                    "\u23f1\ufe0f \u0627\u0644\u0634\u063a\u0644 \u062f\u0647 "
                    "\u0637\u0627\u0644 \u0623\u0643\u062a\u0631 \u0645\u0646 "
                    f"{self.turn_budget_seconds} \u062b\u0627\u0646\u064a\u0629\u060c "
                    "\u0641\u0648\u0642\u0641\u062a \u0647\u0646\u0627. "
                    "\u062c\u0631\u0651\u0628 \u062a\u0642\u0633\u064a\u0645\u0647 "
                    "\u0644\u062e\u0637\u0648\u0627\u062a \u0623\u0635\u063a\u0631."
                )

            tool_calls = message.get("tool_calls") or []
            assistant_message: dict = {"role": "assistant", "content": message.get("content") or ""}
            if tool_calls:
                assistant_message["tool_calls"] = tool_calls
            messages.append(assistant_message)

            if not tool_calls:
                answer = (message.get("content") or "").strip()
                text_call = parse_text_tool_call(answer, self.tools)
                if text_call is None:
                    return answer or "(the model returned an empty reply)"
                # The model has no native tool calling: it asked for a tool in
                # JSON, so run it and hand the result back as plain text.
                name, arguments = text_call
                if self.on_event:
                    self.on_event("tool", {"name": name, "arguments": arguments})
                result = self.tools.call(name, arguments)
                if self.on_event:
                    self.on_event("result", {"name": name, "result": result})
                messages.append(
                    {"role": "user", "content": f"TOOL RESULT for {name}:\n{result}"}
                )
                continue

            for call in tool_calls:
                name, arguments = self._parse_call(call)
                if self.on_event:
                    self.on_event("tool", {"name": name, "arguments": arguments})
                result = self.tools.call(name, arguments)
                if self.on_event:
                    self.on_event("result", {"name": name, "result": result})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or f"call_{step}_{name}",
                        "content": result,
                    }
                )

        return (
            f"⚠️ stopped after {self.max_steps} steps without a final answer. "
            "The task may be too big for one turn - ask me to continue."
        )

    @staticmethod
    def _parse_call(call: dict) -> tuple[str, dict]:
        function = call.get("function") or {}
        name = str(function.get("name") or "").strip()
        raw = function.get("arguments")
        if isinstance(raw, dict):
            return name, raw
        try:
            parsed = json.loads(raw or "{}")
        except (TypeError, ValueError):
            return name, {}
        return name, parsed if isinstance(parsed, dict) else {}

    def _trim(self, messages: list[dict]) -> None:
        """Keep the system prompt plus the last N messages, never mid tool-call."""
        if len(messages) <= self.history_limit:
            return
        system = messages[0] if messages and messages[0].get("role") == "system" else None
        budget = self.history_limit - (1 if system else 0)
        tail = messages[-budget:]
        # A turn must start with a user message: a tool result whose assistant
        # tool_calls were trimmed away is rejected by every provider.
        for i, msg in enumerate(tail):
            if msg.get("role") == "user":
                tail = tail[i:]
                break
        else:
            tail = []
        messages[:] = ([system] if system else []) + tail


_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def parse_text_tool_call(content: str, tools: Tools) -> tuple[str, dict] | None:
    """Read a tool request out of plain text, for models without tool calling.

    Accepts {"tool": "shell", "arguments": {...}} either bare or in a JSON code
    block. Returns None when the text is an ordinary answer.
    """
    text = (content or "").strip()
    if not text:
        return None
    candidates = [m.group(1) for m in _FENCED_JSON.finditer(text)]
    if text.startswith("{") and text.endswith("}"):
        candidates.append(text)
    known = set(tools.names())
    for raw in candidates:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        name = data.get("tool") or data.get("name") or data.get("function")
        arguments = data.get("arguments", data.get("args", data.get("parameters", {})))
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                continue
        if isinstance(name, str) and name in known and isinstance(arguments, dict):
            return name, arguments
    return None
