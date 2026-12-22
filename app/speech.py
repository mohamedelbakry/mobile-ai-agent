"""Speaking: text in, a real audio file out.

He talks to the agent from his phone, so sometimes he wants the answer spoken
rather than read. This turns text into an audio file two ways, whichever of his
keys answers first:

- Gemini TTS: returns raw PCM (24 kHz, 16-bit, mono) which is wrapped into a
  normal WAV file here, with no extra dependency.
- Groq TTS (Orpheus): returns a finished WAV over the OpenAI-compatible
  /audio/speech endpoint, with a Saudi-Arabic model for Arabic text.

The file that comes out is a real file: it is read back for its length before
anyone claims it worked.
"""

from __future__ import annotations

import base64
import re
import wave
from io import BytesIO
from pathlib import Path

import requests

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_MODEL = "gemini-3.1-flash-tts-preview"
GEMINI_VOICE = "Kore"
GROQ_BASE = "https://api.groq.com/openai/v1"
GROQ_MODEL_AR = "canopylabs/orpheus-arabic-saudi"
GROQ_MODEL_EN = "canopylabs/orpheus-v1-english"
GROQ_VOICE = "troy"
TIMEOUT = 90
MAX_CHARS = 1500


class SpeechError(Exception):
    pass


def _looks_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def _wav_from_pcm(pcm: bytes, rate: int = 24000) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm)
    return buffer.getvalue()


def duration_of(path) -> float:
    """Length in seconds, read from the file itself."""
    with wave.open(str(path), "rb") as handle:
        frames = handle.getnframes()
        rate = handle.getframerate() or 1
    return round(frames / float(rate), 2)


def _gemini(text: str, api_key: str, model: str, voice: str, timeout: int) -> bytes:
    payload = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    try:
        reply = requests.post(
            f"{GEMINI_BASE}/models/{model}:generateContent",
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise SpeechError(f"could not reach Gemini TTS: {type(exc).__name__}") from exc
    if reply.status_code >= 400:
        raise SpeechError(f"Gemini TTS refused ({reply.status_code}): {reply.text[:200]}")
    try:
        part = reply.json()["candidates"][0]["content"]["parts"][0]
        inline = part.get("inlineData") or part.get("inline_data") or {}
        raw = base64.b64decode(inline["data"])
    except Exception as exc:  # no audio came back
        raise SpeechError(f"Gemini TTS returned no audio: {reply.text[:200]}") from exc
    mime = str(inline.get("mimeType") or inline.get("mime_type") or "")
    rate = 24000
    found = re.search(r"rate=(\d+)", mime)
    if found:
        rate = int(found.group(1))
    if raw[:4] == b"RIFF":
        return raw
    return _wav_from_pcm(raw, rate)


def _groq(text: str, api_key: str, model: str, voice: str, timeout: int) -> bytes:
    try:
        reply = requests.post(
            f"{GROQ_BASE}/audio/speech",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": model, "input": text, "voice": voice, "response_format": "wav"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise SpeechError(f"could not reach Groq TTS: {type(exc).__name__}") from exc
    if reply.status_code == 401:
        raise SpeechError("the Groq key was rejected by the speech endpoint (401)")
    if reply.status_code == 429:
        raise SpeechError("Groq TTS is rate limited right now (429)")
    if reply.status_code >= 400:
        raise SpeechError(f"Groq TTS refused ({reply.status_code}): {reply.text[:250]}")
    if not reply.content:
        raise SpeechError("Groq TTS returned an empty file")
    return reply.content


def speak(
    text: str,
    out_path,
    gemini_key: str = "",
    groq_key: str = "",
    gemini_model: str = GEMINI_MODEL,
    gemini_voice: str = GEMINI_VOICE,
    groq_model: str = "",
    groq_voice: str = GROQ_VOICE,
    timeout: int = TIMEOUT,
) -> dict:
    """Turn text into a WAV at out_path. Returns who made it and how long it is."""
    spoken = (text or "").strip()
    if not spoken:
        raise SpeechError("there is no text to speak")
    if len(spoken) > MAX_CHARS:
        spoken = spoken[:MAX_CHARS]
    if not gemini_key and not groq_key:
        raise SpeechError("no key is configured for text to speech")

    arabic = _looks_arabic(spoken)
    model_choice = groq_model or (GROQ_MODEL_AR if arabic else GROQ_MODEL_EN)

    attempts: list[tuple[str, callable]] = []
    if gemini_key:
        attempts.append(("gemini", lambda: _gemini(spoken, gemini_key, gemini_model, gemini_voice, timeout)))
    if groq_key:
        attempts.append(("groq", lambda: _groq(spoken, groq_key, model_choice, groq_voice, timeout)))

    errors = []
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    for name, call in attempts:
        try:
            audio = call()
        except SpeechError as exc:
            errors.append(f"{name}: {exc}")
            continue
        if not audio:
            errors.append(f"{name}: empty audio")
            continue
        target.write_bytes(audio)
        try:
            seconds = duration_of(target)
        except Exception as exc:
            errors.append(f"{name}: wrote a file that is not readable audio ({type(exc).__name__})")
            continue
        if seconds <= 0:
            errors.append(f"{name}: wrote {seconds}s of audio")
            continue
        return {
            "path": str(target),
            "provider": name,
            "model": gemini_model if name == "gemini" else model_choice,
            "seconds": seconds,
            "bytes": target.stat().st_size,
        }
    raise SpeechError("no speech provider worked -> " + " | ".join(errors)[:400])


def add_speech_tool(tools, workspace, outbox, settings) -> None:
    """Register say, which speaks a reply and sends it as a voice note."""
    from .tools import Tool, _obj

    gemini_key = getattr(settings, "gemini_api_key", "")
    groq_key = settings.api_key if (settings.provider or "").lower() == "groq" else ""
    gemini_model = getattr(settings, "tts_model", "") or GEMINI_MODEL
    gemini_voice = getattr(settings, "tts_voice", "") or GEMINI_VOICE
    groq_voice = getattr(settings, "tts_groq_voice", "") or GROQ_VOICE

    def say(text, name=""):
        filename = (name or "voice-note").strip().replace(" ", "-")[-40:]
        if not filename.lower().endswith(".wav"):
            filename += ".wav"
        target = workspace.resolve(filename)
        result = speak(
            text,
            target,
            gemini_key=gemini_key,
            groq_key=groq_key,
            gemini_model=gemini_model,
            gemini_voice=gemini_voice,
            groq_voice=groq_voice,
        )
        line = (
            f"made {Path(result['path']).name}: {result['seconds']}s, "
            f"{result['bytes']} bytes, spoken by {result['provider']}"
        )
        try:
            sent = outbox.send_voice(result["path"])
            return f"{line}; {sent}"
        except Exception as exc:  # no chat bound (web chat) is not a failure
            return (
                f"{line}; not delivered to a chat ({exc}). "
                f"The file is at {result['path']} in the workspace."
            )

    tools.add(
        Tool(
            "say",
            "Speak a text reply as a real audio file (a voice note) and send it to "
            "the owner's chat. Use it when he asks for a voice reply or when a short "
            "answer is easier to hear than to read. Arabic and English both work.",
            _obj(
                {
                    "text": {"type": "string", "description": "What to say, in his language"},
                    "name": {"type": "string", "description": "Optional file name"},
                },
                ["text"],
            ),
            say,
        )
    )
