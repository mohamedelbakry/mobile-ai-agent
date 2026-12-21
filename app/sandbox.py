"""The sandbox: one folder, and everything the agent does stays inside it.

Two rules, both enforced here rather than asked for in the prompt:
  * file paths are resolved against the workspace root and may not escape it;
  * shell commands run with a cleaned environment, so the model's API key and
    the bot token are never visible to a command the model writes.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

MAX_OUTPUT_CHARS = 8000

# Only these variables are passed to shell commands. Anything holding a secret
# (MODEL_API_KEY, TELEGRAM_BOT_TOKEN, ...) is dropped.
PASS_THROUGH_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "TZ", "SHELL", "USER")


class SandboxError(Exception):
    """Raised for a path or command that the sandbox refuses."""


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[clipped {len(text) - limit} chars]...\n{text[-half:]}"


class Sandbox:
    def __init__(self, root: str | Path, shell_timeout: int = 60) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.shell_timeout = shell_timeout

    # ---------------------------------------------------------------- paths
    def resolve(self, path: str) -> Path:
        """Turn a model-supplied path into a real path inside the workspace."""
        raw = str(path or "").strip()
        if not raw:
            raise SandboxError("empty path")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise SandboxError(
                f"refused: {path!r} is outside the workspace ({self.root}). "
                "Use a path relative to the workspace."
            )
        return resolved

    # ---------------------------------------------------------------- files
    def write_text(self, path: str, content: str) -> str:
        target = self.resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "" if content is None else str(content)
        target.write_text(text, encoding="utf-8")
        return f"wrote {len(text.encode('utf-8'))} bytes to {self.rel(target)}"

    def read_text(self, path: str, max_bytes: int = 200_000) -> str:
        target = self.resolve(path)
        if not target.exists():
            raise SandboxError(f"no such file: {self.rel(target)}")
        if target.is_dir():
            raise SandboxError(f"{self.rel(target)} is a directory, use list_files")
        data = target.read_bytes()[:max_bytes]
        return data.decode("utf-8", errors="replace")

    def list_dir(self, path: str = ".") -> str:
        target = self.resolve(path)
        if not target.exists():
            raise SandboxError(f"no such directory: {self.rel(target)}")
        if target.is_file():
            return f"{self.rel(target)} ({target.stat().st_size} bytes)"
        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        if not entries:
            return f"{self.rel(target)} is empty"
        lines = []
        for entry in entries[:400]:
            if entry.is_dir():
                lines.append(f"{self.rel(entry)}/")
            else:
                lines.append(f"{self.rel(entry)}  ({entry.stat().st_size} bytes)")
        return "\n".join(lines)

    def rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root)) or "."
        except ValueError:
            return str(path)

    # ---------------------------------------------------------------- shell
    def env(self) -> dict[str, str]:
        env = {"HOME": str(self.root), "PWD": str(self.root)}
        for key in PASS_THROUGH_ENV:
            if key in os.environ:
                env[key] = os.environ[key]
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        return env

    def run(self, command: str, timeout: int | None = None) -> str:
        cmd = str(command or "").strip()
        if not cmd:
            raise SandboxError("empty command")
        limit = int(timeout or self.shell_timeout)
        try:
            proc = subprocess.run(
                ["/bin/sh", "-lc", cmd],
                cwd=str(self.root),
                env=self.env(),
                capture_output=True,
                text=True,
                timeout=limit,
            )
        except subprocess.TimeoutExpired:
            return f"command timed out after {limit}s: {cmd}"
        except FileNotFoundError as exc:  # no /bin/sh (unlikely)
            return f"could not start a shell: {exc}"

        out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(no output)"
        return f"exit code {proc.returncode}\n{_clip(out)}"
