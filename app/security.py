"""Security recon: what the agent can check, and where it is allowed to look.

Two honest pieces:

- CVEs: the public NVD API, no key, so a package or product name comes back with
  real CVE ids, severities and dates instead of a guess.
- Ports and technology: a plain TCP connect scan plus the response headers of a
  site. Fast, no dependencies, no nmap binary.

And one hard rule, in code and not just in the prompt: it only scans hosts that
are on the allowed list. Scanning someone else's machine without permission is
not a clever trick, it is the thing that gets people in trouble, so the tool
refuses with a sentence instead of pretending it cannot.
"""

from __future__ import annotations

import re
import socket
import time

import requests

NVD_API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
DEFAULT_ALLOWED = ("scanme.nmap.org", "localhost", "127.0.0.1", "::1")
MAX_PORTS = 60
MAX_CVE = 8
TIMEOUT = 30


class SecurityError(Exception):
    pass


def _allowed(host: str, extra: str = "") -> bool:
    allowed = set(DEFAULT_ALLOWED)
    for item in (extra or "").split(","):
        item = item.strip().lower()
        if item:
            allowed.add(item)
    return (host or "").strip().lower() in allowed


def parse_ports(ports: str) -> list[int]:
    """'22,80,443' or '1-1024' (capped) -> a list of port numbers."""
    found: list[int] = []
    for chunk in str(ports or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "-" in chunk:
            start, _, end = chunk.partition("-")
            if start.strip().isdigit() and end.strip().isdigit():
                low, high = int(start), int(end)
                if low > high:
                    low, high = high, low
                found.extend(range(low, min(high, low + MAX_PORTS) + 1))
        elif chunk.isdigit():
            found.append(int(chunk))
    unique = sorted({port for port in found if 0 < port < 65536})
    if len(unique) > MAX_PORTS:
        raise SecurityError(f"too many ports at once (max {MAX_PORTS})")
    return unique


def port_scan(host: str, ports: str = "22,80,443,8080,8443", allowed_extra: str = "") -> str:
    target = (host or "").strip().lower()
    if not target:
        raise SecurityError("no host given")
    if not _allowed(target, allowed_extra):
        raise SecurityError(
            f"I will not scan {target}: only hosts you are allowed to test are on the "
            "list (scanme.nmap.org by default, plus anything in SCAN_ALLOWED_HOSTS). "
            "Scanning a machine you do not own is not something I do."
        )
    wanted = parse_ports(ports)
    if not wanted:
        raise SecurityError("no valid ports given")
    open_ports: list[int] = []
    closed = 0
    timed_out = 0
    started = time.time()
    for port in wanted:
        try:
            with socket.create_connection((target, port), timeout=1.5):
                open_ports.append(port)
        except socket.timeout:
            timed_out += 1
        except OSError:
            closed += 1
    elapsed = round(time.time() - started, 1)
    if open_ports:
        detail = ", ".join(str(port) for port in open_ports)
        return (
            f"{target}: open {len(open_ports)} of {len(wanted)} ports checked "
            f"({detail}); {closed} closed or filtered; {elapsed}s"
        )
    note = ""
    if timed_out == len(wanted):
        note = (
            " Every port timed out rather than refusing, which usually means this "
            "network blocks outbound connections to that host, not that the host is "
            "closed. Worth checking with http_fetch before drawing a conclusion."
        )
    return f"{target}: no open ports among {len(wanted)} checked ({elapsed}s).{note}"


def cve_lookup(query: str, limit: int = 5, timeout: int = TIMEOUT) -> str:
    term = (query or "").strip()
    if not term:
        raise SecurityError("no product or keyword given")
    try:
        reply = requests.get(
            NVD_API,
            params={"keywordSearch": term, "resultsPerPage": 50},
            headers={"User-Agent": "sanad-agent/1.0"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise SecurityError(f"could not reach the CVE database: {type(exc).__name__}") from exc
    if reply.status_code == 403:
        raise SecurityError("the CVE database is rate limiting right now (403), try again in a minute")
    if reply.status_code >= 400:
        raise SecurityError(f"the CVE database returned {reply.status_code}")
    try:
        data = reply.json()
    except ValueError:
        raise SecurityError("the CVE database returned something that is not JSON")
    items = data.get("vulnerabilities") or []
    if not items:
        return f"no CVEs found for {term}"
    # The API answers oldest first; the newest ones are what matter.
    items = sorted(
        items,
        key=lambda item: (item.get("cve") or {}).get("published") or "",
        reverse=True,
    )
    wanted = max(1, min(int(limit), MAX_CVE))
    lines = [
        f"{data.get('totalResults', len(items))} CVEs mention {term}; "
        f"the newest {min(wanted, len(items))}:"
    ]
    for item in items[:wanted]:
        cve = (item.get("cve") or {})
        ident = cve.get("id") or "?"
        published = (cve.get("published") or "")[:10]
        metrics = cve.get("metrics") or {}
        severity = ""
        for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            if metrics.get(key):
                data_block = (metrics[key][0] or {}).get("cvssData") or {}
                severity = data_block.get("baseSeverity") or severity
                score = data_block.get("baseScore")
                if score is not None:
                    severity = f"{severity} {score}".strip()
                break
        description = ""
        for entry in cve.get("descriptions") or []:
            if entry.get("lang") == "en":
                description = re.sub(r"\s+", " ", entry.get("value") or "")
                break
        lines.append(f"- {ident} ({published}) {severity or 'no score'}: {description[:220]}")
    return "\n".join(lines)


def site_tech(url: str, timeout: int = 20) -> str:
    """What a site says it runs: server, framework hints, security headers."""
    target = (url or "").strip()
    if not target:
        raise SecurityError("no url given")
    if not re.match(r"(?i)^https?://", target):
        target = "https://" + target
    try:
        reply = requests.get(
            target,
            headers={"User-Agent": "Mozilla/5.0 (compatible; sanad-agent/1.0)"},
            timeout=timeout,
            allow_redirects=True,
        )
    except requests.RequestException as exc:
        raise SecurityError(f"could not reach the site: {type(exc).__name__}") from exc
    headers = {key.lower(): value for key, value in reply.headers.items()}
    interesting = [
        "server",
        "x-powered-by",
        "via",
        "x-generator",
        "cf-ray",
        "x-vercel-id",
        "x-nextjs-cache",
    ]
    found = [f"{key}: {headers[key]}" for key in interesting if key in headers]
    security_headers = [
        "strict-transport-security",
        "content-security-policy",
        "x-frame-options",
        "x-content-type-options",
        "referrer-policy",
        "permissions-policy",
    ]
    missing = [key for key in security_headers if key not in headers]
    generator = ""
    match = re.search(r'(?i)<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)', reply.text or "")
    if match:
        generator = match.group(1)
    parts = [f"{target} -> {reply.status_code}"]
    if found:
        parts.append("headers: " + "; ".join(found))
    if generator:
        parts.append(f"generator: {generator}")
    parts.append(
        "missing security headers: " + (", ".join(missing) if missing else "none")
    )
    return "\n".join(parts)


def add_security_tools(tools, allowed_extra: str = "") -> None:
    """Register cve_lookup, port_scan and site_tech."""
    from .tools import Tool, _obj

    tools.add(
        Tool(
            "cve_lookup",
            "Look up real published CVEs for a product, package or keyword in the NVD "
            "database. Use it before claiming a version is safe or vulnerable.",
            _obj(
                {
                    "query": {"type": "string", "description": "Product, package or keyword"},
                    "limit": {"type": "integer", "description": "How many to return (max 8)"},
                },
                ["query"],
            ),
            lambda query, limit=5: cve_lookup(query, limit),
        )
    )
    tools.add(
        Tool(
            "port_scan",
            "Check which TCP ports answer on a host. Only for hosts you are allowed to "
            "test: scanme.nmap.org by default, plus SCAN_ALLOWED_HOSTS. It refuses "
            "anything else.",
            _obj(
                {
                    "host": {"type": "string", "description": "Hostname or IP to check"},
                    "ports": {"type": "string", "description": "e.g. 22,80,443 or 1-100"},
                },
                ["host"],
            ),
            lambda host, ports="22,80,443,8080,8443": port_scan(host, ports, allowed_extra),
        )
    )
    tools.add(
        Tool(
            "site_tech",
            "Say what a website runs on and which security headers it is missing, from "
            "its own response headers. Public sites only.",
            _obj({"url": {"type": "string", "description": "Full URL"}}, ["url"]),
            lambda url: site_tech(url),
        )
    )
