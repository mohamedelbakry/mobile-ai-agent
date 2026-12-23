"""Entry point: `python -m app` runs Telegram if a token is set, else the CLI.

  python -m app           # Telegram bot when TELEGRAM_BOT_TOKEN is set
  python -m app --cli     # force the terminal interface
  python -m app --check   # test the model key/model name and exit
  python -m app --tools   # list the enabled tools and exit
"""

from __future__ import annotations

import os
import sys
import time

from .agent import Agent
from .attachments import Attachments
from .browser_tool import add_browser_tools, find_chromium
from .cli import print_event, run_cli
from .config import Settings, load_env_file
from .analysis import add_analysis_tools
from .db_tool import add_database_tools
from .decision import add_decision_tool
from .uploads import UploadStore, add_upload_tools
from .devices import DeviceStore
from .files_tool import Outbox, add_delivery_tool, add_file_tools
from .github_tool import add_github_tools
from .gmail_tool import add_gmail_tools, probe as gmail_probe
from .health import start_health_server, start_self_ping
from .market import add_market_tools
from .memory import Memory, add_memory_tools
from .schedules import ScheduleStore, Scheduler, add_schedule_tools
from .security import add_security_tools
from .store import open_db
from .llm import LLMError
from .router import Router, add_second_opinion_tool, build_models, vision_candidates
from .sessions import SessionStore
from .speech import add_speech_tool
from .telegram_bot import TelegramBot
from .tools import build_tools
from .gmail_auth import SETTING_KEY as GMAIL_SETTING_KEY
from .gmail_auth import GmailConsent
from .settings_store import SettingsStore
from .webchat import start_web_chat
from .vision import DEFAULT_MODEL as VISION_MODEL
from .vision import add_vision_tool
from .workspace import Workspace

AGENT_NAME = "Sanad"
OWNER = "Mohamed"


def live_gmail_token(settings: Settings, store) -> str:
    """The token his own consent minted wins over anything left in the environment.

    A refresh token only appears through a consent screen while the service is
    running, so the stored one is always the newer one. An environment value can
    only be a leftover, and must never shadow it.
    """
    stored = store.get(GMAIL_SETTING_KEY) if store is not None else ""
    return (stored or "").strip() or (settings.gmail_refresh_token or "").strip()


def build(settings: Settings) -> Agent:
    workspace = Workspace(settings.workspace_dir, shell_timeout=settings.shell_timeout)
    tools = build_tools(
        workspace,
        enable_browser=settings.enable_browser,
        enable_shell=settings.enable_shell,
    )
    db = open_db(settings.memory_path, settings.turso_url, settings.turso_token)
    memory = Memory(db)
    settings_store = SettingsStore(db)
    # A refresh token can only come from a consent screen while the service is
    # already running, so the one in the database is the live one. An environment
    # value can only be older than that, so it never wins.
    live_token = live_gmail_token(settings, settings_store)
    if live_token:
        settings.gmail_refresh_token = live_token
    add_memory_tools(tools, memory)
    schedules = ScheduleStore(db, settings.task_timezone)
    add_schedule_tools(tools, schedules)
    outbox = Outbox()
    add_file_tools(tools, workspace)
    add_delivery_tool(tools, workspace, outbox)
    add_speech_tool(tools, workspace, outbox, settings)
    add_market_tools(tools, workspace)
    add_security_tools(tools, allowed_extra=(settings.scan_allowed_hosts or ""))
    add_database_tools(tools, db)
    uploads = UploadStore(db)
    add_upload_tools(tools, uploads)
    add_analysis_tools(
        tools, workspace, restore=(lambda path: uploads.restore(path))
    )
    add_decision_tool(tools)
    if settings.api_key:
        candidates = vision_candidates(settings)
        add_vision_tool(
            tools,
            workspace,
            settings.api_key,
            settings.base_url,
            settings.vision_model or VISION_MODEL,
            candidates=candidates or None,
        )
    if settings.github_token:
        add_github_tools(tools, settings.github_token)
    if settings.browserless_api_key or find_chromium():
        # Local Chromium first when the machine has one, Browserless as the fallback.
        add_browser_tools(tools, settings.browserless_api_key)
    if settings.gmail_ready():
        add_gmail_tools(
            tools,
            settings.gmail_client_id,
            settings.gmail_client_secret,
            settings.gmail_refresh_token,
        )
    llm = Router(build_models(settings))
    add_second_opinion_tool(tools, llm)
    agent = Agent(
        llm=llm,
        tools=tools,
        max_steps=settings.max_steps,
        history_limit=settings.history_limit,
        name=AGENT_NAME,
        owner=OWNER,
        workspace=str(workspace.root),
        on_event=print_event,
        memory=memory,
    )
    consent_uri = (
        settings.public_url.rstrip("/") + "/gmail/auth/callback"
        if settings.public_url
        else ""
    )
    agent.gmail_consent = GmailConsent(  # type: ignore[attr-defined]
        settings.gmail_client_id,
        settings.gmail_client_secret,
        consent_uri,
        settings_store,
        owner_email=settings.owner_email,
    )
    agent.schedules = schedules  # type: ignore[attr-defined]
    agent.devices = DeviceStore(db)  # type: ignore[attr-defined]
    agent.uploads = uploads  # type: ignore[attr-defined]
    return agent


def check_model(settings: Settings) -> int:
    problems = settings.problems()
    if problems:
        for problem in problems:
            print(f"✗ {problem}")
        return 2
    print(f"provider : {settings.provider}")
    print(f"model    : {settings.model}")
    print(f"endpoint : {settings.base_url}{settings.chat_path}")
    models = build_models(settings)
    for model in models:
        print(f"chain    : {model.tier:6s} {model.label()}")
    readers = [c["name"] for c in vision_candidates(settings)]
    if readers:
        print(f"vision   : {' -> '.join(readers)}")
    db = open_db(settings.memory_path, settings.turso_url, settings.turso_token)
    memory = Memory(db)
    settings_store = SettingsStore(db)
    # A refresh token can only come from a consent screen while the service is
    # already running, so the one in the database is the live one. An environment
    # value can only be older than that, so it never wins.
    live_token = live_gmail_token(settings, settings_store)
    if live_token:
        settings.gmail_refresh_token = live_token
    add_memory_tools(tools, memory)
    schedules = ScheduleStore(db, settings.task_timezone)
    add_schedule_tools(tools, schedules)
    if settings.github_token:
        add_github_tools(tools, settings.github_token)
    if settings.gmail_ready():
        add_gmail_tools(
            tools,
            settings.gmail_client_id,
            settings.gmail_client_secret,
            settings.gmail_refresh_token,
        )
    llm = Router(models)
    try:
        reply = llm.complete([{"role": "user", "content": "Reply with the single word: ready"}])
    except LLMError as exc:
        print(f"✗ model call failed: {exc}")
        return 1
    print(f"✓ model replied: {(reply.get('content') or '').strip()[:200]!r}")
    return 0


def send_telegram(token: str, chat_id: int | None, text: str) -> None:
    """One message to the owner, for a scheduled task's result."""
    if not token or not chat_id:
        return
    import requests

    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text[:4000]},
            timeout=20,
        )
    except Exception:  # a failed notification is not worth a crash
        pass


def start_scheduler(sessions: SessionStore, settings: Settings, notify=None) -> Scheduler | None:
    """Run the schedule in this process, whatever the interface is."""
    store = getattr(sessions.agent, "schedules", None)
    if store is None:
        return None
    scheduler = Scheduler(
        store,
        run=lambda text: sessions.respond("schedule", text),
        notify=notify,
    )
    scheduler.start()
    return scheduler


def _stay_up(
    settings: Settings,
    status: str,
    sessions=None,
    attach=None,
    devices=None,
    uploads=None,
    agent=None,
) -> int:
    """Keep a host container up when there is nothing to serve yet.

    Used when a host expects a long-running web service (PORT is set) but
    Telegram is not configured. The health endpoint says what is missing and
    no bot is started, so the fail-closed rule still holds. Without this the
    process would drop into the terminal interface, find no stdin, and exit,
    leaving the host to restart it in a loop.
    """
    if settings.port:
        start_web_chat(
            settings.port,
            sessions.respond if sessions is not None else (lambda _k, _m: ""),
            status,
            settings.web_chat_token,
            AGENT_NAME,
            attach=attach,
            devices=devices,
            uploads=uploads,
            gmail=getattr(agent, "gmail_consent", None) if agent is not None else None,
        )
        print(f"web chat on :{settings.port} ({status})", flush=True)
    if settings.self_ping_url:
        start_self_ping(settings.self_ping_url, settings.self_ping_seconds)
        print(f"self-ping every {settings.self_ping_seconds}s", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    load_env_file()
    settings = Settings.from_env()
    agent = build(settings)

    if settings.port:
        # Host start-up: say what this container can actually do, so the log is
        # the proof and nobody has to guess.
        print(
            "posture     : "
            f"shell={'on' if settings.enable_shell else 'off'}, "
            f"browser={'local+remote' if (settings.browserless_api_key and find_chromium()) else ('local' if find_chromium() else ('browserless' if settings.browserless_api_key else ('on' if settings.enable_browser else 'off')))}, "
            f"memory={'turso' if settings.turso_url else 'local'}",
            flush=True,
        )
        print(f"tools       : {', '.join(agent.tools.names())}", flush=True)
        chain = " -> ".join(f"{m.tier}:{m.label()}" for m in getattr(agent.llm, "models", []))
        print(f"model chain : {chain or settings.provider + '/' + settings.model}", flush=True)
        readers = " -> ".join(c["name"] for c in vision_candidates(settings))
        print(f"vision chain: {readers or 'none'}", flush=True)
        consent = getattr(agent, "gmail_consent", None)
        if consent is None:
            print("gmail link  : no consent object", flush=True)
        else:
            print(
                "gmail link  : "
                f"{'ready' if consent.ready else 'not ready'}, "
                f"redirect={consent.redirect_uri or 'none'}, "
                f"public_url={settings.public_url or 'none'}",
                flush=True,
            )

    if settings.gmail_ready():
        print(f"gmail check : {gmail_probe(settings.gmail_client_id, settings.gmail_client_secret, settings.gmail_refresh_token)}", flush=True)
    else:
        print("gmail check : not configured (GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN unset)", flush=True)

    if "--tools" in argv:
        print("\n".join(agent.tools.names()))
        return 0
    if "--check" in argv:
        return check_model(settings)

    if "--approve-code" in argv:
        devices = getattr(agent, "devices", None)
        if devices is None:
            print("✗ no device store is available")
            return 2
        code = ""
        at = argv.index("--approve-code")
        if at + 1 < len(argv):
            code = argv[at + 1]
        result = devices.approve(code, label="phone")
        if not result.get("ok"):
            print(f"✗ {result.get('error')}")
            return 1
        print(f"✓ device {result['device_id']} approved; its page will pick up the cookie")
        return 0
    if "--devices" in argv:
        devices = getattr(agent, "devices", None)
        if devices is None:
            print("✗ no device store is available")
            return 2
        rows = devices.devices()
        if not rows:
            print("no devices enrolled")
        for row in rows:
            state = "revoked" if row.get("revoked") else "active"
            print(
                f"{row['id']:>3}  {state:7s}  {row.get('label')}  "
                f"created {row.get('created_at')}  last seen {row.get('last_seen') or 'never'}"
            )
        return 0
    if "--revoke-device" in argv:
        devices = getattr(agent, "devices", None)
        if devices is None:
            print("✗ no device store is available")
            return 2
        at = argv.index("--revoke-device")
        target = argv[at + 1] if at + 1 < len(argv) else ""
        result = devices.revoke(target)
        if not result.get("ok"):
            print(f"✗ {result.get('error')}")
            return 1
        print(f"✓ device {result['device_id']} revoked")
        return 0

    sessions = SessionStore(agent, max_sessions=50)
    # The chat page hands uploads to the same attachment path Telegram uses:
    # images go to vision, PDFs to text extraction, voice notes to Whisper.
    web_gmail = getattr(agent, "gmail_consent", None)
    web_devices = getattr(agent, "devices", None)
    web_uploads = getattr(agent, "uploads", None)
    web_attachments = Attachments(
        token=settings.telegram_token or "",
        directory=settings.workspace_dir / "attachments",
        model_api_key=settings.api_key,
        model_base_url=settings.base_url,
    )

    if settings.telegram_token and "--cli" not in argv:
        problems = settings.telegram_problems()
        if problems:
            for problem in problems:
                print(f"✗ {problem}")
            print("\nThe bot fails closed: it will not run without a known owner id.")
            if not settings.port:
                return 2
            return _stay_up(
                settings,
                "not serving: " + problems[0],
                sessions,
                web_attachments,
                web_devices,
                web_uploads,
                agent=agent,
            )
        if settings.port:
            start_web_chat(
                settings.port, sessions.respond, "telegram listening",
                settings.web_chat_token, AGENT_NAME, attach=web_attachments,
                devices=web_devices, uploads=web_uploads, gmail=web_gmail,
            )
            print(f"web chat on :{settings.port}", flush=True)
        if settings.self_ping_url:
            start_self_ping(settings.self_ping_url, settings.self_ping_seconds)
        start_scheduler(
            sessions,
            settings,
            notify=lambda text: send_telegram(settings.telegram_token, settings.owner_id, text),
        )
        attachments = Attachments(
            token=settings.telegram_token,
            directory=settings.workspace_dir / "attachments",
            api_base="https://api.telegram.org",
            model_api_key=settings.api_key,
            model_base_url=settings.base_url,
        )
        def respond_to_owner(chat_id, text):
            outbox.bind(settings.telegram_token, chat_id)
            return sessions.respond(chat_id, text)

        bot = TelegramBot(
            token=settings.telegram_token,
            respond=respond_to_owner,
            owner_id=settings.owner_id,
            allowed_user_ids=settings.allowed_user_ids,
            attachments=attachments,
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

    start_scheduler(sessions, settings)

    if settings.port:
        # Host mode, no Telegram token yet: stay up and say so on /.
        return _stay_up(
            settings,
            "waiting for Telegram credentials",
            sessions,
            web_attachments,
            web_devices,
            web_uploads,
            agent=agent,
        )

    return run_cli(sessions, agent, settings, name=AGENT_NAME)


if __name__ == "__main__":
    raise SystemExit(main())
