"""Read-only GitHub tools, for the owner's own account.

The token is a personal access token with read scope only. Nothing here writes:
no commits, no issues, no settings. Every call returns text, and an error is a
sentence the model can read, not an exception.
"""

from __future__ import annotations

import base64

import requests

API = "https://api.github.com"
TIMEOUT = 20
MAX_FILE_CHARS = 8000


class GitHubError(Exception):
    pass


class GitHub:
    def __init__(self, token: str, base_url: str = API, timeout: int = TIMEOUT) -> None:
        self.token = (token or "").strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get(self, path: str, params: dict | None = None):
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mobile-ai-agent",
        }
        try:
            reply = requests.get(
                f"{self.base_url}{path}", headers=headers, params=params, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise GitHubError(f"network error: {type(exc).__name__}") from exc
        if reply.status_code == 401:
            raise GitHubError("token rejected (401). Check GITHUB_TOKEN.")
        if reply.status_code == 404:
            raise GitHubError("not found (404). Check the repo and path.")
        if reply.status_code == 403:
            raise GitHubError("forbidden (403): rate limit or missing scope.")
        if reply.status_code >= 400:
            raise GitHubError(f"GitHub returned {reply.status_code}")
        try:
            return reply.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned something that was not JSON") from exc

    # ------------------------------------------------------------------ tools
    def repos(self, limit: int = 10) -> str:
        data = self._get(
            "/user/repos", {"per_page": max(1, min(50, int(limit))), "sort": "updated"}
        )
        if not data:
            return "no repositories"
        lines = []
        for repo in data:
            lines.append(
                f"{repo.get('full_name')} | {'private' if repo.get('private') else 'public'}"
                f" | {repo.get('language') or '-'} | updated {str(repo.get('updated_at'))[:10]}"
                f" | {(repo.get('description') or '')[:80]}"
            )
        return "\n".join(lines)

    def file(self, repo: str, path: str, ref: str = "") -> str:
        params = {"ref": ref} if ref else None
        data = self._get(f"/repos/{repo}/contents/{path.lstrip('/')}", params)
        if isinstance(data, list):
            return "\n".join(f"{item.get('type')}: {item.get('path')}" for item in data) or (
                "empty directory"
            )
        content = data.get("content") or ""
        try:
            text = base64.b64decode(content).decode("utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            raise GitHubError(f"could not decode file: {type(exc).__name__}") from exc
        if len(text) > MAX_FILE_CHARS:
            text = text[:MAX_FILE_CHARS] + f"\n... (truncated, {len(text)} characters total)"
        return text

    def issues(self, repo: str, state: str = "open", limit: int = 10) -> str:
        data = self._get(
            f"/repos/{repo}/issues",
            {"state": state, "per_page": max(1, min(50, int(limit)))},
        )
        if not data:
            return f"no {state} issues"
        lines = []
        for issue in data:
            lines.append(
                f"#{issue.get('number')} [{issue.get('state')}] {issue.get('title')}"
                f" | by {((issue.get('user') or {}).get('login')) or '?'}"
                f" | {str(issue.get('updated_at'))[:10]}"
            )
        return "\n".join(lines)

    def issue(self, repo: str, number: int) -> str:
        data = self._get(f"/repos/{repo}/issues/{int(number)}")
        body = (data.get("body") or "")[:4000]
        return (
            f"#{data.get('number')} [{data.get('state')}] {data.get('title')}\n"
            f"by {((data.get('user') or {}).get('login')) or '?'}"
            f" on {str(data.get('created_at'))[:10]}\n\n{body}"
        )

    def whoami(self) -> str:
        data = self._get("/user")
        return f"{data.get('login')} ({data.get('name') or 'no name'})"


def add_github_tools(tools, token: str, base_url: str = API) -> None:
    """Register the read-only GitHub tools on a Tools registry."""
    from .tools import Tool, _obj

    gh = GitHub(token, base_url=base_url)
    tools.add(
        Tool(
            "github_repos",
            "List repositories on the owner's GitHub account, most recently updated first.",
            _obj({"limit": {"type": "integer", "description": "How many (default 10)"}}, []),
            lambda limit=10: gh.repos(limit),
        )
    )
    tools.add(
        Tool(
            "github_file",
            "Read a file (or list a directory) from a GitHub repository the owner can see.",
            _obj(
                {
                    "repo": {"type": "string", "description": "owner/name"},
                    "path": {"type": "string", "description": "Path inside the repo"},
                    "ref": {"type": "string", "description": "Branch or commit (optional)"},
                },
                ["repo", "path"],
            ),
            lambda repo, path, ref="": gh.file(repo, path, ref),
        )
    )
    tools.add(
        Tool(
            "github_issues",
            "List issues and pull requests on a repository.",
            _obj(
                {
                    "repo": {"type": "string", "description": "owner/name"},
                    "state": {"type": "string", "description": "open, closed or all"},
                    "limit": {"type": "integer", "description": "How many (default 10)"},
                },
                ["repo"],
            ),
            lambda repo, state="open", limit=10: gh.issues(repo, state, limit),
        )
    )
    tools.add(
        Tool(
            "github_issue",
            "Read one issue or pull request, with its body.",
            _obj(
                {
                    "repo": {"type": "string", "description": "owner/name"},
                    "number": {"type": "integer", "description": "Issue number"},
                },
                ["repo", "number"],
            ),
            lambda repo, number: gh.issue(repo, number),
        )
    )
