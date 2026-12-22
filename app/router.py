"""One request, several free providers: pick the model that fits, then fall back.

The agent runs on free tiers, and every free tier rate-limits or goes down at
some point (Groq 8,000 tokens a minute; Gemini answering 503 "high demand").
Failing his request because one provider blinked is not acceptable, so this
module does two things:

1. Choose. The strongest model that fits the task, and the fastest one when the
   task is simple: a one-line question with no tool rounds yet goes to the small
   fast model; a long turn, a tool-heavy turn, or an image goes to the strong one.
2. Fall back. On a 429, a 5xx, a timeout or any provider error, move to the next
   provider in the chain instead of handing the owner an error.

Each provider is spoken to over the OpenAI protocol, so a new one is one entry
in the chain. Only providers with a key are in it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .llm import LLM, LLMError

# A turn this short, with no tool round behind it yet, is "simple".
SIMPLE_CHARS = 600
SIMPLE_TOTAL_CHARS = 4000

IMAGE_PART_TYPES = ("image_url", "image", "input_image")


@dataclass
class Model:
    """One provider + one model, ready to be called."""

    provider: str
    model: str
    base_url: str
    api_key: str = ""
    chat_path: str = "/chat/completions"
    tier: str = "strong"  # "fast" or "strong"
    vision: bool = False
    native_tools: bool = True
    send_temperature: bool = True

    def llm(self) -> LLM:
        # retries=1: the router is the retry. Waiting out one provider's 429
        # for 40s is worse than asking the next provider now.
        return LLM(
            self.base_url,
            self.model,
            self.api_key,
            retries=1,
            native_tools=self.native_tools,
            chat_path=self.chat_path,
            send_temperature=self.send_temperature,
        )

    def label(self) -> str:
        return f"{self.provider}/{self.model}"


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def has_image(messages: list[dict]) -> bool:
    for message in messages:
        content = message.get("content")
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") in IMAGE_PART_TYPES for part in content
        ):
            return True
    return False


def is_simple(messages: list[dict]) -> bool:
    """True when the fast model is the right tool: short, no image, no tool round."""
    if has_image(messages):
        return False
    rounds = sum(
        1 for m in messages if m.get("role") == "assistant" and m.get("tool_calls")
    )
    if rounds:
        return False
    users = [m for m in messages if m.get("role") == "user"]
    if not users:
        return False
    last = _text_of(users[-1]).strip()
    total = sum(len(_text_of(m)) for m in messages)
    return len(last) <= SIMPLE_CHARS and total <= SIMPLE_TOTAL_CHARS


def flatten(messages: list[dict]) -> list[dict]:
    """Tool calls and results as plain text, for a provider that did not make them.

    Gemini signs its own function calls and rejects a history where the call came
    from somewhere else ("missing a thought_signature"). When the router falls
    back mid-turn, the honest fix is to keep the facts and drop the signature
    problem: the same history, written out as text.
    """
    out: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            names = ", ".join(
                (call.get("function") or {}).get("name", "?")
                for call in message["tool_calls"]
            )
            text = (message.get("content") or "").strip()
            out.append(
                {"role": "assistant", "content": (text + f"\n[called tools: {names}]").strip()}
            )
        elif role == "tool":
            out.append(
                {
                    "role": "user",
                    "content": f"tool result ({message.get('name') or 'tool'}): "
                    f"{message.get('content') or ''}",
                }
            )
        else:
            out.append(message)
    return out


class Router:
    """Looks like an LLM to the agent loop; behind it, a chain of providers."""

    def __init__(self, models: list[Model], name: str = "router") -> None:
        if not models:
            raise ValueError("the router needs at least one model")
        self.models = list(models)
        self.name = name
        self.native_tools = any(m.native_tools for m in self.models)
        self.tried: list[str] = []

    @property
    def model(self) -> str:
        return self.models[0].model

    def order(self, messages: list[dict], tools: list[dict] | None = None) -> list[Model]:
        """The chain for this turn: the fitting tier first, then everything else."""
        wants_vision = has_image(messages)
        pool = [m for m in self.models if m.vision] if wants_vision else []
        if not pool:
            pool = list(self.models)
        want = "fast" if is_simple(messages) else "strong"
        other = "strong" if want == "fast" else "fast"
        return [m for m in pool if m.tier == want] + [m for m in pool if m.tier == other]

    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        errors: list[str] = []
        self.tried = []
        for model in self.order(messages, tools):
            self.tried.append(model.label())
            try:
                return model.llm().complete(messages, tools)
            except LLMError as exc:
                errors.append(f"{model.label()}: {exc}")
                if "thought_signature" in str(exc):
                    # A provider that did not make these tool calls wants the same
                    # history without them being function-call parts.
                    try:
                        return model.llm().complete(flatten(messages), tools)
                    except LLMError as again:
                        errors.append(f"{model.label()} (flattened): {again}")
                continue
        raise LLMError("every free provider failed -> " + " | ".join(errors)[:700])


# What each free provider calls its models. Override with <PROVIDER>_MODEL /
# <PROVIDER>_FAST_MODEL in the environment when a provider renames them.
CHAT_PRESETS: dict[str, dict] = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "fast": "openai/gpt-oss-20b",
        "strong": "openai/gpt-oss-120b",
        "vision": "meta-llama/llama-4-scout-17b-16e-instruct",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "fast": "gemini-3.1-flash-lite",
        "strong": "gemini-4-hydrogen",
        "vision": "gemini-3.1-flash-lite",
    },
    "cerebras": {
        "base_url": "https://api.cerebras.ai/v1",
        "fast": "llama3.1-8b",
        "strong": "gpt-oss-120b",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "fast": "meta-llama/llama-3.3-70b-instruct:free",
        "strong": "meta-llama/llama-3.3-70b-instruct:free",
    },
    "cohere": {
        "base_url": "https://api.cohere.ai/compatibility/v1",
        "fast": "command-r7b-12-2024",
        "strong": "command-a-03-2025",
    },
}

# Order the non-primary providers are tried in when their key exists.
FALLBACK_ORDER = ("gemini", "cerebras", "openrouter", "cohere")


def provider_keys(settings) -> dict[str, str]:
    """Which providers the owner has a key for, primary first."""
    keys = {
        "gemini": getattr(settings, "gemini_api_key", ""),
        "cerebras": getattr(settings, "cerebras_api_key", ""),
        "openrouter": getattr(settings, "openrouter_api_key", ""),
        "cohere": getattr(settings, "cohere_api_key", ""),
    }
    return {name: key for name, key in keys.items() if key}


def build_models(settings) -> list[Model]:
    """The chain for this deployment: primary provider, then the rest by key."""
    models: list[Model] = []
    primary = (settings.provider or "groq").strip().lower()
    preset = CHAT_PRESETS.get(primary)

    if settings.api_key and settings.base_url and settings.model:
        strong_model = settings.model
        fast_model = (
            getattr(settings, "fast_model", "")
            or (preset or {}).get("fast")
            or strong_model
        )
        models.append(
            Model(
                provider=primary,
                model=fast_model,
                base_url=settings.base_url,
                api_key=settings.api_key,
                chat_path=settings.chat_path,
                tier="fast",
                native_tools=settings.native_tools,
                send_temperature=settings.send_temperature,
            )
        )
        models.append(
            Model(
                provider=primary,
                model=strong_model,
                base_url=settings.base_url,
                api_key=settings.api_key,
                chat_path=settings.chat_path,
                tier="strong",
                native_tools=settings.native_tools,
                send_temperature=settings.send_temperature,
            )
        )

    keys = provider_keys(settings)
    for name in FALLBACK_ORDER:
        key = keys.get(name)
        if not key or name == primary:
            continue
        entry = CHAT_PRESETS[name]
        fast = (getattr(settings, f"{name}_fast_model", "") or entry["fast"]).strip()
        strong = (getattr(settings, f"{name}_model", "") or entry["strong"]).strip()
        for tier, model_name in (("fast", fast), ("strong", strong)):
            if any(m.provider == name and m.model == model_name for m in models):
                continue
            models.append(
                Model(
                    provider=name,
                    model=model_name,
                    base_url=entry["base_url"],
                    api_key=key,
                    tier=tier,
                )
            )

    if not models:
        # No key anywhere: keep the old behaviour so --check can say what is missing.
        models.append(
            Model(
                provider=primary,
                model=settings.model,
                base_url=settings.base_url,
                api_key=settings.api_key,
                chat_path=settings.chat_path,
                tier="strong",
            )
        )
    return models


def vision_candidates(settings) -> list[dict]:
    """Image readers to try in order: Gemini first, then the primary's own."""
    out: list[dict] = []
    gemini_key = getattr(settings, "gemini_api_key", "")
    if gemini_key:
        entry = CHAT_PRESETS["gemini"]
        preferred = (getattr(settings, "vision_model", "") or "").strip()
        for model_name in [preferred, entry["vision"], entry["strong"]]:
            if not model_name:
                continue
            if any(c["model"] == model_name for c in out):
                continue
            out.append(
                {
                    "name": f"gemini/{model_name}",
                    "base_url": entry["base_url"],
                    "model": model_name,
                    "api_key": gemini_key,
                }
            )
    primary_preset = CHAT_PRESETS.get((settings.provider or "groq").strip().lower()) or {}
    primary_vision = primary_preset.get("vision")
    if settings.api_key and primary_vision:
        out.append(
            {
                "name": f"{settings.provider}/{primary_vision}",
                "base_url": settings.base_url,
                "model": primary_vision,
                "api_key": settings.api_key,
            }
        )
    return out


def add_second_opinion_tool(tools, router: Router) -> None:
    """A tool that asks a *different* provider the same question.

    Same model family, same blind spot: a second opinion is only worth something
    when it comes from another provider.
    """
    from .tools import Tool, _obj

    def second_opinion(question):
        primary = router.models[0].provider
        others = [m for m in router.models if m.provider != primary]
        if not others:
            raise RuntimeError(
                "no second provider is configured, so there is no second opinion to get"
            )
        strong_first = [m for m in others if m.tier == "strong"] + [
            m for m in others if m.tier != "strong"
        ]
        errors = []
        for model in strong_first:
            try:
                reply = model.llm().complete(
                    [{"role": "user", "content": question}], None
                )
                text = (reply.get("content") or "").strip()
                if text:
                    return f"[{model.label()}] {text}"
                errors.append(f"{model.label()}: empty reply")
            except LLMError as exc:
                errors.append(f"{model.label()}: {exc}")
        raise RuntimeError("no second provider answered -> " + " | ".join(errors)[:300])

    tools.add(
        Tool(
            "second_opinion",
            "Ask a different AI provider the same question and get its answer, for "
            "when the owner wants a second opinion or the answer looks wrong.",
            _obj(
                {"question": {"type": "string", "description": "The question to ask"}},
                ["question"],
            ),
            second_opinion,
        )
    )
