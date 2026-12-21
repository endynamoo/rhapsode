"""Discover the addresses this computer can be reached on (LAN and Tailscale)."""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time

from . import proc
_TAILSCALE_RE = re.compile(r"inet (100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+)")


def _run(command: list[str], timeout: float = 2.0) -> str:
    try:
        result = proc.run(command, capture_output=True, text=True, timeout=timeout)
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


_STATUS_TTL = 10.0
_status_cache: tuple[float, dict] | None = None


def _tailscale_status() -> dict:
    """`tailscale status --json`, parsed, cached for a few seconds.

    One /api/network call ran the CLI twice (state, then name), each with a 3 s
    timeout; the answer does not change between the two.
    """
    global _status_cache
    now = time.monotonic()
    if _status_cache is not None and now - _status_cache[0] < _STATUS_TTL:
        return _status_cache[1]
    output = _run(["tailscale", "status", "--json"], timeout=3.0)
    try:
        data = json.loads(output) if output else {}
        data = data if isinstance(data, dict) else {}
    except ValueError:
        data = {}
    _status_cache = (now, data)
    return data


def tailscale_state() -> str:
    """BackendState from the CLI, or 'unknown' when it is not installed."""
    return str(_tailscale_status().get("BackendState") or "unknown")


def tailscale_ips() -> list[str]:
    # The live interface is the reliable signal; the CLI keeps reporting the
    # last address even while Tailscale is stopped.
    ips: set[str] = set(_TAILSCALE_RE.findall(_run(["ifconfig"])))
    if not ips and tailscale_state() == "Running":
        for line in _run(["tailscale", "ip", "-4"]).splitlines():
            line = line.strip()
            if line.count(".") == 3:
                ips.add(line)
    return sorted(ips)


def tailscale_name() -> str:
    data = _tailscale_status()
    if data.get("BackendState") != "Running":
        return ""
    self_info = data.get("Self")
    name = self_info.get("DNSName") if isinstance(self_info, dict) else ""
    return str(name or "").rstrip(".")


def lan_ips() -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


# The address that resolves to this machine. Named for the role rather than the
# platform: the same string is shown on Windows, macOS and Linux.
LOCAL_LABEL = "This computer"


def access_urls(port: int, token: str | None = None) -> list[dict]:
    """Return labelled URLs for reaching the server from elsewhere."""
    suffix = f"?token={token}" if token else ""
    urls: list[dict] = [{"label": LOCAL_LABEL, "url": f"http://127.0.0.1:{port}/"}]

    tail = tailscale_ips()
    for ip in tail:
        urls.append({"label": "Tailscale", "url": f"http://{ip}:{port}/{suffix}"})

    name = tailscale_name()
    if name:
        urls.append({"label": "Tailscale DNS", "url": f"http://{name}:{port}/{suffix}"})

    for ip in lan_ips():
        if ip in tail:
            continue
        urls.append({"label": "Local network", "url": f"http://{ip}:{port}/{suffix}"})

    return urls


def announce_lines(port: int) -> list[str]:
    """What startup prints about remote access: the addresses, never the token.

    Windowed builds send stdout to app.log, and readers attach that file to bug
    reports, so the token itself stays in Settings and the private token file.
    """
    lines = [
        f"  {item['label']}: {item['url']}"
        for item in access_urls(port)
        if item["label"] != LOCAL_LABEL
    ]
    if lines:
        lines.append("  Each address needs the access token: see Settings > Remote access.")
    return lines
