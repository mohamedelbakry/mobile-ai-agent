"""Settings, read from environment variables (or a .env file).

Every knob has a default except the model API key, which only the owner can get.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Free / cheap OpenAI-compatible providers. The agent speaks one protocol
# (POST {base_url}/chat/completions), so switching provider is one variable.
PROVIDER_PRESETS: dict[str, dict] = {
    # Free tier, fast, good at tool calling. Get a key at console.groq.com
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "native_tools": True,
    },
    # Free tier. Get a key at aistudio.google.com
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-helium",
        "native_tools": True,
    },
    # Free models (ids ending in :free). Get a key at openrouter.ai
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "native_tools": True,
    },
    # Anything else that speaks the OpenAI protocol: a local Ollama, a vLLM
    # server, another provider. Set MODEL_BASE_URL and MODEL_NAME.
    "custom": {"base_url": "", "model": "", "native_tools": True},
}

DEFAULT_CHAT_PATH = "/chat/completions"

NO_KEY_PROVIDERS: set[str] = set()


def _int(env: dict[str, str], key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _bool(env: dict[str, str], key: str, default: bool) -> bool:
    raw = (env.get(key) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _optional_int(env: dict[str, str], key: str) -> int | None:
    raw = (env.get(key) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _ids(env: dict[str, str], key: str) -> frozenset[int]:
    raw = (env.get(key) or "").replace(",", " ").split()
    out = set()
    for item in raw:
        try:
            out.add(int(item))
        except ValueError:
            continue
    return frozenset(out)


def load_env_file(path: str | Path = ".env") -> None:
    """Minimal .env loader (no dependency). Existing env vars win."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class Settings:
    provider: str = "groq"
    base_url: str = PROVIDER_PRESETS["groq"]["base_url"]
    chat_path: str = DEFAULT_CHAT_PATH
    model: str = PROVIDER_PRESETS["groq"]["model"]
    api_key: str = ""
    # The small, fast model for simple turns, when the provider has one.
    fast_model: str = ""
    # A second provider or two: the router falls back to these on 429/error.
    gemini_api_key: str = ""
    cerebras_api_key: str = ""
    openrouter_api_key: str = ""
    cohere_api_key: str = ""
    # Image reader. Gemini reads charts properly; Groq's vision model is the fallback.
    vision_model: str = ""
    # Hosts the port scan is allowed to touch, beyond scanme.nmap.org.
    scan_allowed_hosts: str = ""
    # Speech out: Gemini TTS first, Groq's Orpheus second.
    tts_model: str = ""
    tts_voice: str = ""
    tts_groq_voice: str = ""
    native_tools: bool = True
    send_temperature: bool = True
    workspace_dir: Path = Path("./data/workspace")
    data_dir: Path = Path("./data")
    max_steps: int = 12
    shell_timeout: int = 60
    history_limit: int = 40
    telegram_token: str = ""
    owner_id: int | None = None
    allowed_user_ids: frozenset[int] = field(default_factory=frozenset)
    enable_shell: bool = False
    enable_browser: bool = True
    port: int | None = None
    # Free hosts stop an idle web service; a polling bot pings itself to stay up.
    self_ping_url: str = ""
    self_ping_seconds: int = 600
    # Optional account access. Each block is off unless its credentials exist.
    github_token: str = ""
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_refresh_token: str = ""
    browserless_api_key: str = ""
    web_chat_token: str = ""
    # Where this service is reachable from outside, for OAuth redirects.
    public_url: str = ""
    # Whose Google account may be connected: a consent from anyone else is refused.
    owner_email: str = "al3abkary252@gmail.com"
    memory_path: Path = Path("./data/memory.db")
    task_timezone: str = "Africa/Cairo"
    turso_url: str = ""
    turso_token: str = ""

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Settings":
        env = dict(os.environ if env is None else env)

        provider = (env.get("MODEL_PROVIDER") or "groq").strip().lower()
        if provider not in PROVIDER_PRESETS:
            provider = "custom"
        preset = PROVIDER_PRESETS[provider]

        base_url = (env.get("MODEL_BASE_URL") or preset["base_url"]).strip()
        chat_path = (env.get("MODEL_CHAT_PATH") or preset.get("chat_path") or DEFAULT_CHAT_PATH).strip()
        model = (env.get("MODEL_NAME") or preset["model"]).strip()
        api_key = (env.get("MODEL_API_KEY") or "").strip()
        fast_model = (env.get("MODEL_FAST_NAME") or preset.get("fast") or "").strip()

        data_dir = Path(env.get("DATA_DIR") or "./data").expanduser()
        workspace_dir = Path(env.get("WORKSPACE_DIR") or (data_dir / "workspace")).expanduser()

        port_raw = (env.get("PORT") or "").strip()

        native_default = bool(preset.get("native_tools", True))
        native_env = (env.get("MODEL_NATIVE_TOOLS") or "").strip().lower()
        if native_env in ("0", "false", "no"):
            native_default = False
        elif native_env in ("1", "true", "yes"):
            native_default = True

        return cls(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            fast_model=fast_model,
            gemini_api_key=(env.get("GEMINI_API_KEY") or "").strip(),
            cerebras_api_key=(env.get("CEREBRAS_API_KEY") or "").strip(),
            openrouter_api_key=(env.get("OPENROUTER_API_KEY") or "").strip(),
            cohere_api_key=(env.get("COHERE_API_KEY") or "").strip(),
            vision_model=(env.get("VISION_MODEL") or "").strip(),
            scan_allowed_hosts=(env.get("SCAN_ALLOWED_HOSTS") or "").strip(),
            tts_model=(env.get("TTS_MODEL") or "").strip(),
            tts_voice=(env.get("TTS_VOICE") or "").strip(),
            tts_groq_voice=(env.get("TTS_GROQ_VOICE") or "").strip(),
            native_tools=native_default,
            send_temperature=bool(preset.get("temperature", True)),
            chat_path=chat_path,
            workspace_dir=workspace_dir,
            data_dir=data_dir,
            max_steps=_int(env, "MAX_STEPS", 12),
            shell_timeout=_int(env, "SHELL_TIMEOUT", 60),
            history_limit=_int(env, "HISTORY_LIMIT", 40),
            telegram_token=(env.get("TELEGRAM_BOT_TOKEN") or "").strip(),
            owner_id=_optional_int(env, "TELEGRAM_OWNER_ID"),
            allowed_user_ids=_ids(env, "TELEGRAM_ALLOWED_USER_IDS"),
            enable_shell=_bool(env, "ENABLE_SHELL", False),
            enable_browser=_bool(env, "ENABLE_BROWSER", True),
            port=int(port_raw) if port_raw.isdigit() else None,
            self_ping_url=(
                env.get("SELF_PING_URL") or env.get("RENDER_EXTERNAL_URL") or ""
            ).strip(),
            self_ping_seconds=_int(env, "SELF_PING_SECONDS", 600),
            github_token=(env.get("GITHUB_TOKEN") or "").strip(),
            gmail_client_id=(env.get("GMAIL_CLIENT_ID") or "").strip(),
            gmail_client_secret=(env.get("GMAIL_CLIENT_SECRET") or "").strip(),
            gmail_refresh_token=(env.get("GMAIL_REFRESH_TOKEN") or "").strip(),
            browserless_api_key=(env.get("BROWSERLESS_API_KEY") or "").strip(),
            web_chat_token=(env.get("WEB_CHAT_TOKEN") or "").strip(),
            public_url=(
                env.get("SANAD_PUBLIC_URL")
                or env.get("RENDER_EXTERNAL_URL")
                or (f"https://{env['RENDER_EXTERNAL_HOSTNAME']}" if env.get("RENDER_EXTERNAL_HOSTNAME") else "")
            ).strip(),
            memory_path=Path(env.get("MEMORY_PATH") or (data_dir / "memory.db")).expanduser(),
            task_timezone=(env.get("TASK_TIMEZONE") or "Africa/Cairo").strip(),
            turso_url=(env.get("TURSO_DATABASE_URL") or "").strip(),
            turso_token=(env.get("TURSO_AUTH_TOKEN") or "").strip(),
        )

    def problems(self) -> list[str]:
        """Things that would stop the agent from working, in plain words."""
        issues: list[str] = []
        if not self.base_url:
            issues.append("MODEL_BASE_URL is empty")
        if not self.model:
            issues.append("MODEL_NAME is empty")
        if self.provider not in NO_KEY_PROVIDERS and not self.api_key:
            issues.append(f"MODEL_API_KEY is empty (provider={self.provider} needs a key)")
        return issues

    def gmail_ready(self) -> bool:
        return bool(self.gmail_client_id and self.gmail_client_secret and self.gmail_refresh_token)

    def telegram_problems(self) -> list[str]:
        """Why the Telegram bot may not start. It fails closed, never open."""
        issues: list[str] = []
        if not self.telegram_token:
            issues.append("TELEGRAM_BOT_TOKEN is empty")
        if self.owner_id is None:
            issues.append(
                "TELEGRAM_OWNER_ID is empty: the bot will not start without a known "
                "owner. Send the bot a message once; it replies with your numeric id."
            )
        return issues
