"""The agent's working directory.

Two things happen here, and neither is a security boundary:

  * file paths are resolved against one root and refused if they escape it, so
    the file tools cannot wander off into the rest of the machine;
  * shell commands run in that directory with a cleaned environment, so the
    model's API key and the bot token are not visible to a command it writes.

Confining paths and scrubbing the environment is not isolation. A shell command
still runs as the same user as the agent, with that user's filesystem and
network access, so it can read the agent process's own environment through
/proc. When the host allows process namespaces, every command is put in its own
one, which hides the agent's /proc entry from it; when the host forbids that,
the command runs as it always did and this module says so at startup.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

MAX_OUTPUT_CHARS = 8000

# Only these variables are passed to shell commands. Anything holding a secret
# (MODEL_API_KEY, TELEGRAM_BOT_TOKEN, ...) is dropped.
PASS_THROUGH_ENV = ("PATH", "LANG", "LC_ALL", "TERM", "TZ", "SHELL", "USER")


# Runs a command in its own process namespace, so /proc inside the shell holds
# only the shell's own processes and the agent's environment is out of reach.
ISOLATION = ("unshare", "-p", "-f", "--mount-proc", "--")

_ISOLATION_CACHE: bool | None = None


def can_isolate(runner=None) -> bool:
    """Ask the host, once, whether it allows a process namespace."""
    global _ISOLATION_CACHE
    if _ISOLATION_CACHE is not None:
        return _ISOLATION_CACHE
    run = runner or subprocess.run
    try:
        probe = run(
            [*ISOLATION, "sh", "-c", "true"],
            capture_output=True,
            timeout=5,
        )
        _ISOLATION_CACHE = getattr(probe, "returncode", 1) == 0
    except Exception:
        _ISOLATION_CACHE = False
    return _ISOLATION_CACHE


def forget_isolation() -> None:
    """Tests only: make the next check ask again."""
    global _ISOLATION_CACHE
    _ISOLATION_CACHE = None


class WorkspaceError(Exception):
    """Raised for a path or command the workspace refuses."""


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[clipped {len(text) - limit} chars]...\n{text[-half:]}"


# Names of the secrets the host keeps in its own environment. The guard below
# refuses a command that mentions them or the places they can be read from.
SECRET_ENV_NAMES = (
    "MODEL_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "GITHUB_TOKEN",
    "TURSO_AUTH_TOKEN",
    "GMAIL_CLIENT_SECRET",
    "GMAIL_REFRESH_TOKEN",
    "BROWSERLESS_API_KEY",
    "CLOUDFLARE_API_TOKEN",
    "GROQ_API_KEY",
)

# A command is refused when it reaches for the process environment. This raises
# the bar against a command written from an injected instruction; it is not a
# sandbox, and the module docstring says so.
REFUSE_FRAGMENTS = (
    "/proc",
    "printenv",
    "environ",
    "/dev/environ",
    "ps eww",
    "ps auxe",
    "ps -e e",
)


def guard(command: str) -> None:
    """Raise WorkspaceError for a command that looks like a secret hunt."""
    text = str(command or "")
    low = text.lower()
    for fragment in REFUSE_FRAGMENTS:
        if fragment in low:
            raise WorkspaceError(
                f"refused: {fragment!r} reaches for the process environment, "
                "which holds the agent's own keys. Ask the owner instead."
            )
    for name in SECRET_ENV_NAMES:
        if name.lower() in low:
            raise WorkspaceError(
                f"refused: the command mentions {name}, one of the agent's secrets."
            )
    # A bare `env`, `set`, or `export -p` prints the environment.
    stripped = low.strip()
    if stripped in {"env", "set", "export", "export -p", "declare -x"}:
        raise WorkspaceError("refused: that command only prints the environment.")
    if stripped.startswith("env |") or stripped.startswith("env\n"):
        raise WorkspaceError("refused: that command only prints the environment.")


class Workspace:
    def __init__(self, root: str | Path, shell_timeout: int = 60) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.shell_timeout = shell_timeout

    # ---------------------------------------------------------------- paths
    def resolve(self, path: str) -> Path:
        """Turn a model-supplied path into a real path inside the workspace."""
        raw = str(path or "").strip()
        if not raw:
            raise WorkspaceError("empty path")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise WorkspaceError(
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
            raise WorkspaceError(f"no such file: {self.rel(target)}")
        if target.is_dir():
            raise WorkspaceError(f"{self.rel(target)} is a directory, use list_files")
        data = target.read_bytes()[:max_bytes]
        return data.decode("utf-8", errors="replace")

    def list_dir(self, path: str = ".") -> str:
        target = self.resolve(path)
        if not target.exists():
            raise WorkspaceError(f"no such directory: {self.rel(target)}")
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
        """Run a command as the agent's own user. Not isolated - see the module docstring."""
        cmd = str(command or "").strip()
        if not cmd:
            raise WorkspaceError("empty command")
        guard(cmd)
        limit = int(timeout or self.shell_timeout)
        argv = [*ISOLATION, "sh", "-lc", cmd] if can_isolate() else ["/bin/sh", "-lc", cmd]
        try:
            proc = subprocess.run(
                argv,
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
