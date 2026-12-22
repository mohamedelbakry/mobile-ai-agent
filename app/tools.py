"""The agent's tools.

Each tool is a plain Python function plus a JSON schema the model reads.
Adding a tool = one `@tool(...)` function; nothing else in the code changes.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any, Callable

import requests

from .workspace import Workspace, WorkspaceError

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HTTP_TIMEOUT = 30
MAX_PAGE_CHARS = 20_000


class _TextExtractor(HTMLParser):
    """Very small HTML to text converter (skips script/style, keeps structure)."""

    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section"}
    SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.SKIP:
            self._skip_depth += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
        raw = re.sub(r"\n\s*\n+", "\n\n", raw)
        return raw.strip()


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:  # broken markup: fall back to a crude strip
        return re.sub(r"<[^>]+>", " ", html)
    return parser.text()


class ToolError(Exception):
    pass


class Tool:
    def __init__(self, name: str, description: str, parameters: dict, handler: Callable[..., str]):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.handler = handler

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": _short(self.description, MAX_TOOL_DESC),
                "parameters": _trim_params(self.parameters),
            },
        }


class Tools:
    """Registry of tools available to one agent."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self._tools.values()]

    def call(self, name: str, arguments: dict) -> str:
        tool = self._tools.get(name)
        if tool is None:
            return f"error: unknown tool {name!r}. Available: {', '.join(self.names())}"
        try:
            return tool.handler(**arguments)
        except TypeError as exc:
            return f"error: bad arguments for {name}: {exc}"
        except WorkspaceError as exc:
            return f"error: {exc}"
        except Exception as exc:  # a tool must never kill the loop
            return f"error: {name} failed: {type(exc).__name__}: {exc}"


# The whole tool list travels with every single request, and on a free tier the
# tokens per minute are the real limit: 32 tools with full descriptions came to
# ~3,500 tokens before the user had typed anything. Descriptions are cut to what
# the model needs to choose the tool; the long explanation lives in the README.
MAX_TOOL_DESC = 130
MAX_PARAM_DESC = 70


def _short(text: str, limit: int) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut + "."


def _trim_params(parameters: dict) -> dict:
    """Same shape, shorter prose: names and types carry most of the meaning."""
    if not isinstance(parameters, dict):
        return parameters
    trimmed = dict(parameters)
    props = parameters.get("properties")
    if isinstance(props, dict):
        new_props = {}
        for name, spec in props.items():
            if isinstance(spec, dict):
                spec = dict(spec)
                if "description" in spec:
                    spec["description"] = _short(spec["description"], MAX_PARAM_DESC)
            new_props[name] = spec
        trimmed["properties"] = new_props
    return trimmed


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


def build_tools(
    workspace: Workspace,
    enable_browser: bool = True,
    enable_shell: bool = False,
) -> Tools:
    """Wire the standard tool set to one working directory.

    enable_shell is a real choice, not decoration: a shell command runs with the
    same permissions as this process, so it can read anything the process can
    read. Leave it off unless the agent runs inside a container or VM you are
    willing to expose.
    """
    tools = Tools()

    if enable_shell:
        tools.add(
            Tool(
                "shell",
                "Run a shell command (Linux, /bin/sh) with the agent's own permissions. "
                "Use it for python, git, curl, scripts. Returns exit code plus stdout/stderr.",
                _obj(
                    {
                        "command": {"type": "string", "description": "The command to run"},
                        "timeout": {
                            "type": "integer",
                            "description": f"Seconds before it is killed (default {workspace.shell_timeout})",
                        },
                    },
                    ["command"],
                ),
                lambda command, timeout=None: workspace.run(command, timeout),
            )
        )

    tools.add(
        Tool(
            "write_file",
            "Create or overwrite a text file in the workspace.",
            _obj(
                {
                    "path": {"type": "string", "description": "Path relative to the workspace"},
                    "content": {"type": "string", "description": "Full file content"},
                },
                ["path", "content"],
            ),
            lambda path, content: workspace.write_text(path, content),
        )
    )

    tools.add(
        Tool(
            "read_file",
            "Read a text file from the workspace.",
            _obj({"path": {"type": "string", "description": "Path relative to the workspace"}}, ["path"]),
            lambda path: workspace.read_text(path),
        )
    )

    tools.add(
        Tool(
            "list_files",
            "List the workspace, or one folder inside it.",
            _obj(
                {"path": {"type": "string", "description": "Folder, default '.'"}},
                [],
            ),
            lambda path=".": workspace.list_dir(path),
        )
    )

    tools.add(
        Tool(
            "http_fetch",
            "Fetch a URL and return its readable text (HTML is converted to text). "
            "Use it for APIs, docs and pages that need no login.",
            _obj(
                {
                    "url": {"type": "string", "description": "Full URL, including https://"},
                    "method": {"type": "string", "description": "GET or POST (default GET)"},
                    "body": {"type": "string", "description": "Raw request body for POST"},
                    "headers": {
                        "type": "object",
                        "description": "Optional extra headers, e.g. {'Content-Type': 'application/json'}",
                    },
                },
                ["url"],
            ),
            _http_fetch,
        )
    )

    tools.add(
        Tool(
            "web_search",
            "Search the web (DuckDuckGo) and return titles, URLs and snippets. "
            "Follow up with http_fetch on the URLs you want to read.",
            _obj(
                {
                    "query": {"type": "string", "description": "Search words"},
                    "count": {"type": "integer", "description": "How many results, default 5"},
                },
                ["query"],
            ),
            _web_search,
        )
    )

    if enable_browser:
        tools.add(
            Tool(
                "browser",
                "Open a URL in a real headless Chromium and return the rendered text, "
                "for pages that need JavaScript. Requires the optional playwright install.",
                _obj({"url": {"type": "string", "description": "Full URL"}}, ["url"]),
                _browser,
            )
        )

    return tools


def _http_fetch(url: str, method: str = "GET", body: str | None = None, headers: dict | None = None) -> str:
    url = str(url or "").strip()
    if not re.match(r"^https?://", url):
        return "error: url must start with http:// or https://"
    send_headers = {"User-Agent": USER_AGENT}
    send_headers.update(headers or {})
    verb = (method or "GET").upper()
    try:
        if verb == "POST":
            resp = requests.post(url, data=(body or "").encode("utf-8"), headers=send_headers, timeout=HTTP_TIMEOUT)
        else:
            resp = requests.get(url, headers=send_headers, timeout=HTTP_TIMEOUT)
    except requests.RequestException as exc:
        return f"error: request failed: {exc}"

    content_type = resp.headers.get("Content-Type", "")
    payload = resp.text[:400_000]
    if "html" in content_type.lower():
        payload = html_to_text(payload)
    if len(payload) > MAX_PAGE_CHARS:
        payload = payload[:MAX_PAGE_CHARS] + "\n...[truncated]"
    return f"HTTP {resp.status_code} ({content_type or 'unknown type'})\n{payload}"


_RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]*href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_SNIPPET_RE = re.compile(
    r'class="result__snippet"[^>]*>(?P<snippet>.*?)</a>', re.DOTALL | re.IGNORECASE
)


def _clean(fragment: str) -> str:
    return html_to_text(re.sub(r"<[^>]+>", " ", fragment)).replace("\n", " ").strip()


def _web_search(query: str, count: int = 5) -> str:
    query = str(query or "").strip()
    if not query:
        return "error: empty query"
    try:
        count = max(1, min(int(count or 5), 10))
    except (TypeError, ValueError):
        count = 5
    try:
        resp = requests.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"User-Agent": USER_AGENT},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException as exc:
        return f"error: search failed: {exc}"
    if resp.status_code != 200:
        return f"error: search returned HTTP {resp.status_code}"

    titles = list(_RESULT_RE.finditer(resp.text))
    snippets = [_clean(m.group("snippet")) for m in _SNIPPET_RE.finditer(resp.text)]
    if not titles:
        return "no results (the search engine may be rate limiting; try http_fetch on a known URL)"

    lines = []
    for i, match in enumerate(titles[:count]):
        url = match.group("url")
        if "uddg=" in url:  # DuckDuckGo redirect wrapper
            from urllib.parse import parse_qs, unquote, urlparse

            qs = parse_qs(urlparse(url).query)
            url = unquote(qs.get("uddg", [url])[0])
        title = _clean(match.group("title"))
        snippet = snippets[i] if i < len(snippets) else ""
        lines.append(f"{i + 1}. {title}\n   {url}\n   {snippet}")
    return "\n".join(lines)


def _browser(url: str) -> str:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return (
            "error: browser tool needs playwright. Install it with:\n"
            "  pip install playwright && python -m playwright install --with-deps chromium"
        )
    url = str(url or "").strip()
    if not re.match(r"^https?://", url):
        return "error: url must start with http:// or https://"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            page = browser.new_page(user_agent=USER_AGENT)
            page.goto(url, timeout=45_000, wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            text = page.inner_text("body")
            title = page.title()
            browser.close()
    except Exception as exc:
        return f"error: browser failed: {type(exc).__name__}: {exc}"
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    if len(text) > MAX_PAGE_CHARS:
        text = text[:MAX_PAGE_CHARS] + "\n...[truncated]"
    return f"{title}\n{url}\n\n{text}"
