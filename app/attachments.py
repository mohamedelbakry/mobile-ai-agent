"""Files the owner sends: PDFs, images and voice notes.

Telegram gives a bot a file id, not the bytes, so each one is downloaded into
the workspace first. Then:

- PDF: text is pulled out with pypdf and handed to the model as text.
- voice / audio: transcribed with Whisper on the same key as the model, when the
  provider offers it (Groq does, on the free tier).
- image: saved, and described honestly. The default model on Groq cannot see
  images, so the model is told where the file is instead of being handed a
  picture it cannot read.

Nothing here is silent: whatever cannot be read comes back as a sentence the
owner can act on.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import requests

MAX_TEXT_CHARS = 12000
MAX_BYTES = 20 * 1024 * 1024  # Telegram's own bot download limit is 20 MB
TRANSCRIBE_PATH = "/audio/transcriptions"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".bmp"}
AUDIO_SUFFIXES = {".ogg", ".m4a", ".mp3", ".wav", ".opus", ".webm", ".aac", ".amr", ".3gp"}
TEXT_SUFFIXES = {".txt", ".csv", ".md", ".json", ".log", ".py", ".js", ".html", ".xml", ".yml", ".yaml"}


class AttachmentError(Exception):
    pass


def safe_name(name: str, fallback: str = "file") -> str:
    keep = "".join(c for c in (name or "") if c.isalnum() or c in "._- ")
    keep = keep.strip().replace(" ", "_")
    return (keep or fallback)[-80:]


class Attachments:
    def __init__(
        self,
        token: str,
        directory: str | Path,
        api_base: str = "https://api.telegram.org",
        model_api_key: str = "",
        model_base_url: str = "",
        whisper_model: str = "whisper-large-v3",
        timeout: int = 60,
    ) -> None:
        self.token = token
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.api_base = api_base.rstrip("/")
        self.model_api_key = (model_api_key or "").strip()
        self.model_base_url = (model_base_url or "").rstrip("/")
        self.whisper_model = whisper_model
        self.timeout = timeout

    # ------------------------------------------------------------- download
    def download(self, file_id: str, name: str = "") -> Path:
        info = requests.get(
            f"{self.api_base}/bot{self.token}/getFile",
            params={"file_id": file_id},
            timeout=self.timeout,
        )
        data = info.json() if info.content else {}
        if not data.get("ok"):
            raise AttachmentError(f"Telegram would not hand over the file: {data.get('description')}")
        remote = (data.get("result") or {}).get("file_path") or ""
        if not remote:
            raise AttachmentError("Telegram returned no file path")
        if int((data.get("result") or {}).get("file_size") or 0) > MAX_BYTES:
            raise AttachmentError("file is larger than 20 MB, which is Telegram's limit for bots")
        target = self.dir / safe_name(name or Path(remote).name)
        reply = requests.get(
            f"{self.api_base}/file/bot{self.token}/{remote}", timeout=self.timeout
        )
        if reply.status_code >= 400:
            raise AttachmentError(f"download failed ({reply.status_code})")
        target.write_bytes(reply.content)
        return target

    # ------------------------------------------------------------- reading
    def pdf_text(self, path: Path, max_chars: int = MAX_TEXT_CHARS) -> str:
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise AttachmentError("PDF reading needs pypdf: pip install pypdf") from exc
        try:
            reader = PdfReader(str(path))
            pages = [(page.extract_text() or "") for page in reader.pages]
        except Exception as exc:  # noqa: BLE001
            raise AttachmentError(f"could not read that PDF: {type(exc).__name__}") from exc
        text = "\n".join(pages).strip()
        if not text:
            raise AttachmentError("that PDF has no extractable text (it may be a scan)")
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n... (truncated, {len(text)} characters total)"
        return f"{len(pages)} page(s):\n{text}"

    def transcribe(self, path: Path) -> str:
        if not self.model_api_key or not self.model_base_url:
            raise AttachmentError("voice notes need MODEL_API_KEY and a provider that transcribes")
        try:
            with path.open("rb") as handle:
                reply = requests.post(
                    f"{self.model_base_url}{TRANSCRIBE_PATH}",
                    headers={"Authorization": f"Bearer {self.model_api_key}"},
                    files={"file": (path.name, handle)},
                    data={"model": self.whisper_model},
                    timeout=self.timeout * 2,
                )
        except requests.RequestException as exc:
            raise AttachmentError(f"transcription failed: {type(exc).__name__}") from exc
        if reply.status_code >= 400:
            raise AttachmentError(f"transcription failed ({reply.status_code}): {reply.text[:150]}")
        text = (reply.json().get("text") or "").strip()
        if not text:
            raise AttachmentError("the transcription came back empty")
        return text

    # --------------------------------------------------------- web uploads
    def save_upload(self, data: bytes, name: str = "") -> Path:
        """Keep bytes uploaded from the chat page, under the attachments folder."""
        if not data:
            raise AttachmentError("the file arrived empty")
        stamp = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
        clean = safe_name(name or "upload", "upload")
        target = self.dir / f"{stamp}-{clean}"
        target.write_bytes(data)
        return target

    def owns(self, path) -> bool:
        """True only for a file this object wrote, so a path from the page is safe."""
        try:
            return Path(path).resolve().parent == self.dir.resolve()
        except OSError:
            return False

    def describe(self, path, kind: str = "", caption: str = "") -> str:
        """The same prompt Telegram attachments produce, for a file already on disk."""
        target = Path(path)
        suffix = target.suffix.lower()
        if not kind:
            if suffix in IMAGE_SUFFIXES:
                kind = "image"
            elif suffix in AUDIO_SUFFIXES:
                kind = "voice note"
            else:
                kind = "file"
        head = f"The owner sent a {kind or 'file'}: {target.name} (saved at {target})."
        try:
            if suffix == ".pdf":
                body = "Extracted text:\n" + self.pdf_text(target)
            elif kind in ("voice note", "audio") or suffix in AUDIO_SUFFIXES:
                body = "Transcription:\n" + self.transcribe(target)
            elif kind == "image" or suffix in IMAGE_SUFFIXES:
                body = (
                    "It is an image. Call look_at_image with this path to see it, then answer "
                    "and ask what to do with it. The file is on disk if a tool can be pointed at it."
                )
            elif suffix in TEXT_SUFFIXES:
                body = "Its text:\n" + target.read_text(errors="replace")[:MAX_TEXT_CHARS]
            else:
                body = f"I do not know how to read {suffix or 'that file type'} yet."
        except AttachmentError as exc:
            body = f"I could not read it: {exc}"
        except OSError as exc:
            body = f"I could not open it: {type(exc).__name__}"
        prompt = f"{head}\n{body}"
        if caption:
            prompt += f"\n\nThe owner's message with it: {caption}"
        return prompt

    # ------------------------------------------------------------- routing
    def handle(self, message: dict) -> str:
        """Turn one Telegram message with a file into a prompt for the agent."""
        caption = (message.get("caption") or "").strip()
        kind = ""
        file_id = ""
        name = ""
        for key, label in (
            ("document", "document"),
            ("voice", "voice note"),
            ("audio", "audio"),
            ("video_note", "video note"),
        ):
            item = message.get(key)
            if item:
                kind = label
                file_id = item.get("file_id") or ""
                name = item.get("file_name") or ""
                break
        if not file_id and message.get("photo"):
            kind = "image"
            file_id = (message["photo"][-1] or {}).get("file_id") or ""

        if not file_id:
            return ""

        try:
            path = self.download(file_id, name or f"{kind.replace(' ', '_')}.bin")
        except AttachmentError as exc:
            return f"The owner sent a {kind or 'file'} but I could not fetch it: {exc}"

        return self.describe(path, kind, caption)
