"""Looking at an image, through a model that can actually see.

His screenshots are how he asks most questions, so this is the difference
between "I cannot see images" and being useful.

Gemini reads a chart properly (title, timeframe, which line is which colour);
the small Groq vision model does not, so Gemini is tried first and Groq is the
fallback when Gemini is busy or rate-limited. The picture goes as an inline
data URL over the OpenAI-compatible chat endpoint, so every provider here is
spoken to the same way.
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path

import requests

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
TIMEOUT = 60
MAX_BYTES = 6_000_000
DEFAULT_QUESTION = (
    "Describe this image in the owner's language (Egyptian Arabic), short. "
    "If it contains text, read the text out exactly. If it is a screenshot of an "
    "app or a website, say what it is and what is on it."
)


class VisionError(Exception):
    pass


def _data_url(path: Path) -> str:
    if path.stat().st_size > MAX_BYTES:
        raise VisionError("that image is too large to send (over 6 MB)")
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    if mime == "image/jpg":
        mime = "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _ask(
    data_url: str,
    question: str,
    base_url: str,
    model: str,
    api_key: str,
    timeout: int,
) -> str:
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": question},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "max_tokens": 700,
    }
    try:
        reply = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise VisionError(f"could not reach the vision model: {type(exc).__name__}") from exc
    if reply.status_code == 401:
        raise VisionError("the model key was rejected (401)")
    if reply.status_code == 404:
        raise VisionError(f"this key does not have the model {model} (404)")
    if reply.status_code == 429:
        raise VisionError("the vision model is rate limited right now (429)")
    if reply.status_code >= 500:
        raise VisionError(f"the vision model is busy right now ({reply.status_code})")
    if reply.status_code >= 400:
        detail = ""
        try:
            detail = str(reply.json().get("error", {}).get("message", ""))[:200]
        except Exception:
            detail = reply.text[:200]
        raise VisionError(f"the vision model refused ({reply.status_code}): {detail}")
    try:
        return reply.json()["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        raise VisionError("the vision model returned something unexpected") from exc


def look(
    path,
    question: str = "",
    api_key: str = "",
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    timeout: int = TIMEOUT,
    candidates: list[dict] | None = None,
) -> str:
    """Ask a vision model about one image file.

    `candidates` is an ordered list of {base_url, model, api_key}; the first one
    that answers wins. Without it, the single provider in the arguments is used.
    """
    target = Path(path)
    if not target.is_file():
        raise VisionError(f"no such image: {path}")
    chain = [
        {
            "name": f"{base_url}/{model}",
            "base_url": base_url,
            "model": model,
            "api_key": api_key,
        }
    ]
    if candidates:
        chain = [c for c in candidates if c.get("api_key")]
        if not chain:
            raise VisionError("no model key is configured, so I cannot look at images")
    if not any(c.get("api_key") for c in chain):
        raise VisionError("no model key is configured, so I cannot look at images")

    data_url = _data_url(target)
    asked = (question or DEFAULT_QUESTION).strip()
    errors: list[str] = []
    for entry in chain:
        try:
            return _ask(
                data_url,
                asked,
                entry["base_url"],
                entry["model"],
                entry["api_key"],
                timeout,
            )
        except VisionError as exc:
            errors.append(f"{entry.get('name') or entry['model']}: {exc}")
            continue
    raise VisionError("no vision model answered -> " + " | ".join(errors)[:400])


def add_vision_tool(
    tools,
    workspace,
    api_key: str,
    base_url: str,
    model: str = DEFAULT_MODEL,
    candidates: list[dict] | None = None,
) -> None:
    """Register look_at_image on a Tools registry."""
    from .tools import Tool, _obj

    def look_at_image(path, question=""):
        target = workspace.resolve(path)
        return look(
            target,
            question,
            api_key=api_key,
            base_url=base_url,
            model=model,
            candidates=candidates,
        )

    tools.add(
        Tool(
            "look_at_image",
            "Look at an image in the workspace and answer a question about it, read "
            "text out of it, or describe it. Use it for screenshots the owner sends.",
            _obj(
                {
                    "path": {"type": "string", "description": "Image path in the workspace"},
                    "question": {"type": "string", "description": "What to ask about it"},
                },
                ["path"],
            ),
            look_at_image,
        )
    )
