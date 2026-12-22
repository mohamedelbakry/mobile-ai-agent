"""Entry point: `python -m app` runs Telegram if a token is set, else the CLI.

  python -m app           # Telegram bot when TELEGRAM_BOT_TOKEN is set
  python -m app --cli     # force the terminal interface
  python -m app --check   # test the model key/model name and exit
  python -m app --tools   # list the enabled tools and exit
"""

from __future__ import annotations

import sys

from .agent import Agent
from .cli import print_event, run_cli
from .config import Settings, load_env_file
from .health import start_health_server
from .llm import LLM, LLMError
from .sessions import SessionStore
from .telegram_bot import TelegramBot
from .tools import build_tools
from .workspace import Workspace

AGENT_NAME = "Agent"
OWNER = "Mohamed"


def build(settings: Settings) -> Agent:
    workspace = Workspace(settings.workspace_dir, shell_timeout=settings.shell_timeout)
    tools = build_tools(
        workspace,
        enable_browser=settings.enable_browser,
        enable_shell=settings.enable_shell,
    )
    llm = LLM(
        settings.base_url,
        settings.model,
        settings.api_key,
        native_tools=settings.native_tools,
        chat_path=settings.chat_path,
        send_temperature=settings.send_temperature,
    )
    return Agent(
        llm=llm,
        tools=tools,
        max_steps=settings.max_steps,
        history_limit=settings.history_limit,
        name=AGENT_NAME,
        owner=OWNER,
        workspace=str(workspace.root),
        on_event=print_event,
    )


def check_model(settings: Settings) -> int:
    problems = settings.problems()
    if problems:
        for problem in problems:
            print(f"✗ {problem}")
        return 2
    print(f"provider : {settings.provider}")
    print(f"model    : {settings.model}")
    print(f"endpoint : {settings.base_url}{settings.chat_path}")
    llm = LLM(
        settings.base_url,
        settings.model,
        settings.api_key,
        retries=2,
        native_tools=settings.native_tools,
        chat_path=settings.chat_path,
        send_temperature=settings.send_temperature,
    )
    try:
        reply = llm.complete([{"role": "user", "content": "Reply with the single word: ready"}])
    except LLMError as exc:
        print(f"✗ model call failed: {exc}")
        return 1
    print(f"✓ model replied: {(reply.get('content') or '').strip()[:200]!r}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    load_env_file()
    settings = Settings.from_env()
    agent = build(settings)

    if "--tools" in argv:
        print("\n".join(agent.tools.names()))
        return 0
    if "--check" in argv:
        return check_model(settings)

    sessions = SessionStore(agent, max_sessions=50)

    if settings.telegram_token and "--cli" not in argv:
        problems = settings.telegram_problems()
        if problems:
            for problem in problems:
                print(f"✗ {problem}")
            print("\nThe bot fails closed: it will not run without a known owner id.")
            return 2
        if settings.port:
            start_health_server(settings.port, AGENT_NAME)
            print(f"health server on :{settings.port}", flush=True)
        bot = TelegramBot(
            token=settings.telegram_token,
            respond=sessions.respond,
            owner_id=settings.owner_id,
            allowed_user_ids=settings.allowed_user_ids,
        )
        print(
            f"{AGENT_NAME} is listening on Telegram for owner {settings.owner_id} "
            f"({settings.model}, shell={'on' if settings.enable_shell else 'off'}).",
            flush=True,
        )
        try:
            bot.run_forever()
        except KeyboardInterrupt:
            return 0
        return 0

    return run_cli(sessions, agent, settings, name=AGENT_NAME)


if __name__ == "__main__":
    raise SystemExit(main())
