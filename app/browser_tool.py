"""A browser on the free host, without a browser on the free host.

The free instance has 512 MB of RAM, which is not enough for Chromium. So the
browser lives at Browserless instead: this module posts a URL to their /content
endpoint, which loads the page in a real headless Chrome (JavaScript and all)
and returns the rendered HTML. We keep the title and the readable text.

The free plan is 1,000 units a month at roughly one unit per 30 seconds of
browser time, and a session is capped at two minutes. The timeout here stays
under that cap so a slow page fails with a sentence instead of a hang.
"""

from __future__ import annotations

import re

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


def add_browser_tools(tools, token: str, endpoint: str = DEFAULT_ENDPOINT, timeout: int = TIMEOUT) -> None:
    """Register the remote-browser tools on a Tools registry."""
    from .tools import Tool, _obj

    browser = Browserless(token, endpoint=endpoint, timeout=timeout)
    tools.add(
        Tool(
            "browser_read",
            "Open a web page in a real browser (JavaScript runs) and return its title "
            "and readable text. Use it for pages that need a browser: search results, "
            "dashboards, anything that renders its content with JavaScript.",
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
