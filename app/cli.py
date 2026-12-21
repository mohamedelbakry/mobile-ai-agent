"""Terminal interface, for running the agent on a computer instead of Telegram."""

from __future__ import annotations

import sys

from .sessions import SessionStore

BANNER = """{name} - local session
workspace: {workspace}
model: {model}
type your request, or /new to clear, /exit to quit.
"""


def run_cli(sessions: SessionStore, agent, settings, name: str = "Agent") -> int:
    print(
        BANNER.format(name=name, workspace=settings.workspace_dir.resolve(), model=settings.model),
        flush=True,
    )
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/exit", "/quit"):
            return 0
        if line == "/new":
            sessions.reset("cli")
            print("(history cleared)")
            continue
        if line == "/tools":
            print(", ".join(agent.tools.names()))
            continue
        answer = sessions.respond("cli", line)
        print(f"\n{name.lower()}> {answer}\n", flush=True)


def print_event(event: str, payload: dict) -> None:
    """Show tool activity on stderr so the answer stays clean on stdout."""
    if event == "tool":
        print(f"  ⚙ {payload['name']}({_short(payload['arguments'])})", file=sys.stderr, flush=True)
    elif event == "result":
        first = (payload["result"] or "").strip().splitlines()[:1]
        print(f"  → {first[0][:160] if first else ''}", file=sys.stderr, flush=True)


def _short(arguments: dict, limit: int = 120) -> str:
    parts = []
    for key, value in (arguments or {}).items():
        text = str(value).replace("\n", " ")
        if len(text) > 60:
            text = text[:57] + "..."
        parts.append(f"{key}={text!r}")
    joined = ", ".join(parts)
    return joined[:limit]
