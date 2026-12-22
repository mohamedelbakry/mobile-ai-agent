"""Making real files, and getting them to his phone.

Two halves, and the second is the one that matters:

  * make_file writes a real PDF, DOCX, XLSX, PPTX, CSV or PNG into the
    workspace. No conversion service, no LibreOffice: each format is written
    natively by a small pure-Python library.
  * send_file hands a file to Telegram as a document or a photo, so it arrives
    on his phone instead of sitting on a server he cannot reach.

The libraries are imported inside the functions that need them, so a host
without one of them still starts and simply says which kind it cannot make.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import requests

MAX_NAME = 80


class FileError(Exception):
    pass


def _clean(path: str, suffix: str) -> Path:
    """A safe name inside the workspace, with the right extension."""
    raw = str(path or "").strip() or "file"
    raw = re.sub(r"[^\w.\-\u0600-\u06FF ]+", "_", raw).strip() or "file"
    raw = re.sub(r"\.{2,}", ".", raw).lstrip(".") or "file"
    if not raw.lower().endswith(suffix):
        raw += suffix
    if len(raw) > MAX_NAME:
        raw = raw[-MAX_NAME:]
    return Path(raw)


def _lines(text: str) -> list[str]:
    return [line.rstrip() for line in str(text or "").splitlines()]


def write_csv(root: Path, path: str, text: str) -> Path:
    target = root / _clean(path, ".csv")
    rows = [line.split(",") for line in _lines(text)]
    with target.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerows(rows)
    return target


def write_pdf(root: Path, path: str, title: str, text: str) -> Path:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise FileError("PDF needs reportlab, which is not installed here") from exc

    target = root / _clean(path, ".pdf")
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(
        str(target), pagesize=A4, topMargin=18 * mm, bottomMargin=18 * mm
    )
    flow = []
    if title:
        flow.append(Paragraph(str(title), styles["Title"]))
        flow.append(Spacer(1, 8))
    for line in _lines(text):
        if not line.strip():
            flow.append(Spacer(1, 6))
            continue
        safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        flow.append(Paragraph(safe, styles["BodyText"]))
    if not flow:
        flow.append(Paragraph("(empty)", styles["BodyText"]))
    doc.build(flow)
    return target


def write_docx(root: Path, path: str, title: str, text: str) -> Path:
    try:
        from docx import Document
    except ImportError as exc:
        raise FileError("DOCX needs python-docx, which is not installed here") from exc

    target = root / _clean(path, ".docx")
    document = Document()
    if title:
        document.add_heading(str(title), level=1)
    for line in _lines(text):
        document.add_paragraph(line)
    document.save(str(target))
    return target


def write_xlsx(root: Path, path: str, title: str, text: str) -> Path:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise FileError("XLSX needs openpyxl, which is not installed here") from exc

    target = root / _clean(path, ".xlsx")
    book = Workbook()
    sheet = book.active
    sheet.title = (str(title) or "Sheet1")[:31]
    for row_index, line in enumerate(_lines(text), start=1):
        for column_index, cell in enumerate(line.split(","), start=1):
            value = cell.strip()
            if re.fullmatch(r"-?\d+", value):
                sheet.cell(row=row_index, column=column_index, value=int(value))
            elif re.fullmatch(r"-?\d+\.\d+", value):
                sheet.cell(row=row_index, column=column_index, value=float(value))
            else:
                sheet.cell(row=row_index, column=column_index, value=value)
    book.save(str(target))
    return target


def write_pptx(root: Path, path: str, title: str, text: str) -> Path:
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise FileError("PPTX needs python-pptx, which is not installed here") from exc

    target = root / _clean(path, ".pptx")
    deck = Presentation()
    slides = []
    current = ("", [])
    for line in _lines(text):
        if line.startswith("#"):
            if current[0] or current[1]:
                slides.append(current)
            current = (line.lstrip("# ").strip(), [])
        elif line.strip():
            current[1].append(line.lstrip("-* ").strip())
    if current[0] or current[1]:
        slides.append(current)
    if not slides:
        slides = [(str(title) or "Slide 1", [])]

    first = deck.slides.add_slide(deck.slide_layouts[0])
    first.shapes.title.text = str(title or slides[0][0] or "Sanad")
    if len(first.placeholders) > 1:
        first.placeholders[1].text = slides[0][0]
    for heading, bullets in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = heading or " "
        frame = slide.placeholders[1].text_frame
        frame.text = bullets[0] if bullets else ""
        for bullet in bullets[1:]:
            paragraph = frame.add_paragraph()
            paragraph.text = bullet
    deck.save(str(target))
    return target


def write_png(root: Path, path: str, title: str, text: str) -> Path:
    """A plain text-on-background image, for when a picture is asked for."""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise FileError("PNG needs Pillow, which is not installed here") from exc

    target = root / _clean(path, ".png")
    width, height = 1000, 600
    image = Image.new("RGB", (width, height), (11, 15, 20))
    draw = ImageDraw.Draw(image)
    draw.text((40, 40), str(title or ""), fill=(226, 232, 240))
    y = 100
    for line in _lines(text)[:20]:
        draw.text((40, y), line[:90], fill=(203, 213, 225))
        y += 24
    image.save(str(target))
    return target


KINDS = {
    "pdf": ".pdf",
    "docx": ".docx",
    "xlsx": ".xlsx",
    "pptx": ".pptx",
    "csv": ".csv",
    "png": ".png",
}


def make_file(root: Path, kind: str, path: str, title: str = "", text: str = "") -> str:
    """Write one file into the workspace and describe what landed."""
    chosen = str(kind or "").strip().lower().lstrip(".")
    if chosen not in KINDS:
        raise FileError(f"unknown kind {kind!r}; use one of {', '.join(sorted(KINDS))}")
    if chosen == "pdf":
        target = write_pdf(root, path, title, text)
    elif chosen == "docx":
        target = write_docx(root, path, title, text)
    elif chosen == "xlsx":
        target = write_xlsx(root, path, title, text)
    elif chosen == "pptx":
        target = write_pptx(root, path, title, text)
    elif chosen == "csv":
        target = write_csv(root, path, text)
    else:
        target = write_png(root, path, title, text)
    size = target.stat().st_size
    return f"wrote {target.name} ({size} bytes, {chosen}) - send it with send_file"


def add_file_tools(tools, workspace) -> None:
    """Register make_file and python_run on a Tools registry."""
    from .tools import Tool, _obj

    def make(kind, path, title="", text=""):
        return make_file(workspace.root, kind, path, title, text)

    tools.add(
        Tool(
            "make_file",
            "Create a real file in the workspace and return its path. Kinds: pdf, "
            "docx, xlsx, pptx, csv, png. For xlsx and csv pass rows of comma "
            "separated values in text. For pptx start a slide with a line that "
            "begins with #. Then call send_file to deliver it to the owner.",
            _obj(
                {
                    "kind": {"type": "string", "description": "pdf, docx, xlsx, pptx, csv or png"},
                    "path": {"type": "string", "description": "File name, e.g. report.pdf"},
                    "title": {"type": "string", "description": "Title or heading"},
                    "text": {"type": "string", "description": "Body text, or CSV rows"},
                },
                ["kind", "path"],
            ),
            make,
        )
    )

    def run_python(code, timeout=60):
        script = workspace.root / "_run.py"
        script.write_text(str(code or ""), encoding="utf-8")
        return workspace.run("python3 _run.py", timeout=timeout)

    tools.add(
        Tool(
            "python",
            "Run Python in the workspace for analysis or data work. The working "
            "directory is the workspace, and anything you print comes back.",
            _obj(
                {
                    "code": {"type": "string", "description": "Python source to run"},
                    "timeout": {"type": "integer", "description": "Seconds (default 60)"},
                },
                ["code"],
            ),
            run_python,
        )
    )


class Outbox:
    """Where a generated file goes: the chat the agent is answering right now.

    The bot binds the chat id before each reply, so send_file always lands in
    the conversation that asked for the file, never somewhere else.
    """

    def __init__(self, api_base: str = "https://api.telegram.org", timeout: int = 120) -> None:
        import threading

        self.api_base = api_base.rstrip("/")
        self.timeout = int(timeout)
        self.token = ""
        self.chat_id = None
        self._lock = threading.Lock()

    def bind(self, token: str, chat_id) -> None:
        with self._lock:
            self.token = token or ""
            self.chat_id = chat_id

    def send(self, path: str, caption: str = "") -> str:
        with self._lock:
            token, chat_id = self.token, self.chat_id
        if not token or chat_id in (None, ""):
            raise FileError(
                "there is no chat to send to right now; write the file and tell "
                "the owner where it is instead"
            )
        target = Path(str(path or "").strip())
        if not target.is_file():
            raise FileError(f"no such file: {path}")
        if target.stat().st_size == 0:
            raise FileError(f"{target.name} is empty")
        photo = target.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
        method = "sendPhoto" if photo else "sendDocument"
        field = "photo" if photo else "document"
        data = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = str(caption)[:1000]
        try:
            with target.open("rb") as handle:
                reply = requests.post(
                    f"{self.api_base}/bot{token}/{method}",
                    data=data,
                    files={field: (target.name, handle)},
                    timeout=self.timeout,
                )
        except requests.RequestException as exc:
            raise FileError(f"upload failed: {type(exc).__name__}") from exc
        if reply.status_code >= 400:
            raise FileError(f"Telegram refused the upload ({reply.status_code})")
        return f"sent {target.name} to the chat"


    def send_voice(self, path: str, caption: str = "") -> str:
        """Send audio as a voice note, falling back to audio, then a document.

        Telegram plays a voice note inline in the chat; that is the point of it.
        """
        with self._lock:
            token, chat_id = self.token, self.chat_id
        if not token or chat_id in (None, ""):
            raise FileError(
                "there is no chat to send to right now; the audio file is written "
                "and the owner has to open it from the workspace"
            )
        target = Path(str(path or "").strip())
        if not target.is_file():
            raise FileError(f"no such file: {path}")
        if target.stat().st_size == 0:
            raise FileError(f"{target.name} is empty")
        data = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = str(caption)[:1000]
        tried = []
        for method, field in (
            ("sendVoice", "voice"),
            ("sendAudio", "audio"),
            ("sendDocument", "document"),
        ):
            try:
                with target.open("rb") as handle:
                    reply = requests.post(
                        f"{self.api_base}/bot{token}/{method}",
                        data=data,
                        files={field: (target.name, handle)},
                        timeout=self.timeout,
                    )
            except requests.RequestException as exc:
                raise FileError(f"upload failed: {type(exc).__name__}") from exc
            if reply.status_code < 400:
                return f"sent {target.name} as {method}"
            tried.append(f"{method} {reply.status_code}")
        raise FileError("Telegram refused the audio (" + ", ".join(tried) + ")")


def add_delivery_tool(tools, workspace, outbox: Outbox) -> None:
    """Register send_file, which delivers a workspace file to the owner."""
    from .tools import Tool, _obj

    def send(path, caption=""):
        target = workspace.resolve(path)
        return outbox.send(str(target), caption)

    tools.add(
        Tool(
            "send_file",
            "Send a file from the workspace to the owner's chat as a document "
            "(photos are sent as photos). Use it after make_file so he actually "
            "receives the file on his phone.",
            _obj(
                {
                    "path": {"type": "string", "description": "Path inside the workspace"},
                    "caption": {"type": "string", "description": "Short caption"},
                },
                ["path"],
            ),
            send,
        )
    )
