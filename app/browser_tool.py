"""A browser, local when the machine has one, remote when it does not.

The 512 MB free host cannot run Chromium, so there the browser lives at
Browserless: this module posts a URL to their /content endpoint, which loads the
page in a real headless Chrome (JavaScript and all) and returns the rendered
HTML. Their free plan is 1,000 units a month, and that quota is a real ceiling.

On a machine that has Chromium installed (the 8 GB host), the local binary is
used first: same result, no quota, no third party. Browserless stays as the
fallback, so a missing or broken local browser costs nothing but a slower page.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import requests
from requests import RequestException as _RequestException
from requests import Timeout as _Timeout

DEFAULT_ENDPOINT = "https://production-sfo.browserless.io/content"
TIMEOUT = 45
MAX_TEXT_CHARS = 6000


class BrowserError(Exception):
    pass


def _strip_tags(html: str) -> str:
    """HTML to readable text, without pulling in a parser dependency."""
    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"(?is)<!--.*?-->", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|article)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
    )
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return text.strip()


def _title(html: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


class Browserless:
    def __init__(self, token: str, endpoint: str = DEFAULT_ENDPOINT, timeout: int = TIMEOUT) -> None:
        self.token = (token or "").strip()
        self.endpoint = endpoint
        self.timeout = int(timeout)

    def fetch(self, url: str, wait_for: str = "") -> str:
        """Load a page in the remote browser and return title plus text."""
        target = str(url or "").strip()
        if not target:
            raise BrowserError("no url given")
        if not re.match(r"(?i)^https?://", target):
            target = "https://" + target
        payload = {"url": target}
        if wait_for:
            payload["waitForSelector"] = {"selector": wait_for, "timeout": (self.timeout - 5) * 1000}
        try:
            reply = requests.post(
                self.endpoint,
                params={"token": self.token},
                json=payload,
                headers={"Cache-Control": "no-cache"},
                timeout=self.timeout,
            )
        except _Timeout as exc:
            raise BrowserError(
                f"the page did not finish loading in {self.timeout}s "
                "(a free session is capped at two minutes)"
            ) from exc
        except _RequestException as exc:
            raise BrowserError(f"could not reach the browser service: {type(exc).__name__}") from exc

        if reply.status_code == 401:
            raise BrowserError("the browser service rejected the token (401)")
        if reply.status_code == 429:
            raise BrowserError("the browser service is rate limited or out of units (429)")
        if reply.status_code >= 400:
            raise BrowserError(f"the browser service returned {reply.status_code}")

        html = reply.text or ""
        if not html.strip():
            raise BrowserError("the page came back empty")
        title = _title(html) or "(no title)"
        text = _strip_tags(html)
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + "\n... (truncated)"
        return f"title: {title}\nurl: {target}\n\n{text}"


CHROMIUM_NAMES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
)
LOCAL_TIMEOUT = 40


def find_chromium() -> str:
    """The local Chromium/Chrome binary, or "" when this machine has none."""
    for name in CHROMIUM_NAMES:
        found = shutil.which(name) if not name.startswith("/") else (name if Path(name).is_file() else "")
        if found:
            return found
    return ""


class LocalChromium:
    """The browser already on the machine, driven headless from the command line."""

    def __init__(self, binary: str = "", timeout: int = LOCAL_TIMEOUT) -> None:
        self.binary = binary or find_chromium()
        self.timeout = int(timeout)

    def available(self) -> bool:
        return bool(self.binary)

    def fetch(self, url: str, wait_for: str = "") -> str:
        target = str(url or "").strip()
        if not target:
            raise BrowserError("no url given")
        if not re.match(r"(?i)^https?://", target):
            target = "https://" + target
        if not self.binary:
            raise BrowserError("this machine has no chromium installed")
        profile = tempfile.mkdtemp(prefix="sanad-chrome-")
        command = [
            self.binary,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            "--mute-audio",
            "--no-first-run",
            f"--user-data-dir={profile}",
            # Let the page's own JavaScript run before the DOM is printed.
            "--virtual-time-budget=8000",
            "--dump-dom",
            target,
        ]
        try:
            done = subprocess.run(
                command,
                capture_output=True,
                timeout=self.timeout,
                text=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise BrowserError(
                f"the local browser did not finish in {self.timeout}s"
            ) from exc
        except OSError as exc:
            raise BrowserError(f"could not start the local browser: {type(exc).__name__}") from exc
        finally:
            shutil.rmtree(profile, ignore_errors=True)
        html = done.stdout or ""
        if not html.strip():
            detail = (done.stderr or "").strip().splitlines()
            hint = f" ({detail[-1][:120]})" if detail else ""
            raise BrowserError(f"the local browser returned nothing{hint}")
        title = _title(html) or "(no title)"
        text = _strip_tags(html)
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + "\n... (truncated)"
        return f"title: {title}\nurl: {target}\n\n{text}"


class Browser:
    """Local Chromium first, Browserless when the machine has no browser."""

    def __init__(self, token: str = "", endpoint: str = DEFAULT_ENDPOINT, timeout: int = TIMEOUT) -> None:
        self.local = LocalChromium()
        self.remote = Browserless(token, endpoint=endpoint, timeout=timeout) if token else None

    def fetch(self, url: str, wait_for: str = "") -> str:
        problems = []
        if self.local.available():
            try:
                return self.local.fetch(url, wait_for)
            except BrowserError as exc:
                problems.append(f"local: {exc}")
        if self.remote is not None:
            try:
                return self.remote.fetch(url, wait_for)
            except BrowserError as exc:
                problems.append(f"remote: {exc}")
                raise BrowserError("; ".join(problems)) from exc
        raise BrowserError("; ".join(problems) or "no browser is available")


def add_browser_tools(tools, token: str, endpoint: str = DEFAULT_ENDPOINT, timeout: int = TIMEOUT) -> None:
    """Register the remote-browser tools on a Tools registry."""
    from .tools import Tool, _obj

    browser = Browser(token, endpoint=endpoint, timeout=timeout)
    tools.add(
        Tool(
            "browser_read",
            "Open a web page in a real browser (JavaScript runs) and return its title "
            "and readable text. Use it for pages that need a browser: search results, "
            "dashboards, anything that renders its content with JavaScript. It uses "
            "the browser on this machine when there is one, and the hosted browser "
            "otherwise.",
            _obj(
                {
                    "url": {"type": "string", "description": "Full URL to open"},
                    "wait_for": {
                        "type": "string",
                        "description": "Optional CSS selector to wait for before reading",
                    },
                },
                ["url"],
            ),
            lambda url, wait_for="": browser.fetch(url, wait_for),
        )
    )
