"""First-run and environment diagnostics for OpenDL.

The doctor is intentionally dependency-free and read-mostly: it may create the
state directory when asked to verify write access, but it never starts a
download, changes credentials, or prints secret values.
"""
from __future__ import annotations

import os
import shutil
import socket
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass

from .. import __version__
from .manager import default_db_path, default_state_dir


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    action: str = ""


def _binary(name: str, env_var: str | None = None) -> Check:
    path = shutil.which(name)
    if path:
        return Check(name, "ok", f"found at {path}")
    hint = f"Install {name} or set {env_var}." if env_var else f"Install {name} if you need this backend."
    return Check(name, "warn", "not found on PATH", hint)


def _writable_dir(path: str, label: str) -> Check:
    try:
        os.makedirs(path, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix=".opendl-doctor-", dir=path)
        os.close(fd)
        os.unlink(probe)
        usage = shutil.disk_usage(path)
        return Check(label, "ok", f"{path} writable; {usage.free // (1024 * 1024)} MiB free")
    except OSError as exc:
        return Check(label, "fail", f"{path}: {exc}", "Choose a writable directory or fix permissions.")


def _qbittorrent_check() -> Check:
    base = os.environ.get("OPENDL_QBITTORRENT_URL", "http://127.0.0.1:8080").rstrip("/")
    user = os.environ.get("OPENDL_QBITTORRENT_USER")
    password = os.environ.get("OPENDL_QBITTORRENT_PASS")
    parsed = urllib.parse.urlparse(base)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=2):
            reachable = True
    except OSError:
        reachable = False
    if not reachable:
        return Check(
            "qbittorrent",
            "warn",
            f"Web UI not reachable at {base}",
            "Start qBittorrent, enable its Web UI, or set OPENDL_QBITTORRENT_URL.",
        )
    if not user or not password:
        return Check(
            "qbittorrent",
            "warn",
            f"Web UI reachable at {base}, credentials not configured",
            "Set OPENDL_QBITTORRENT_USER and OPENDL_QBITTORRENT_PASS.",
        )
    # Verify login without ever printing the password or session cookie.
    try:
        body = urllib.parse.urlencode({"username": user, "password": password}).encode()
        req = urllib.request.Request(base + "/api/v2/auth/login", data=body, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            ok = resp.read().decode(errors="replace").strip() == "Ok."
        return Check(
            "qbittorrent",
            "ok" if ok else "fail",
            f"Web UI reachable at {base}; login {'succeeded' if ok else 'failed'}",
            "" if ok else "Check OPENDL_QBITTORRENT_USER/PASS and qBittorrent Web UI settings.",
        )
    except (OSError, urllib.error.URLError) as exc:
        return Check("qbittorrent", "fail", f"login check failed: {exc}", "Check qBittorrent Web UI and credentials.")


def run_doctor(download_dir: str | None = None) -> dict:
    state_dir = default_state_dir()
    db_path = default_db_path()
    token_path = os.path.join(state_dir, "opendl.token")
    checks: list[Check] = []

    py_ok = sys.version_info >= (3, 10)
    checks.append(Check(
        "python",
        "ok" if py_ok else "fail",
        f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}; OpenDL {__version__}",
        "" if py_ok else "Install Python 3.10 or newer.",
    ))
    checks.append(_writable_dir(state_dir, "state_dir"))
    checks.append(Check(
        "database",
        "ok" if os.path.exists(db_path) else "warn",
        db_path if os.path.exists(db_path) else f"will be created at {db_path}",
        "" if os.path.exists(db_path) else "Run any OpenDL command once to initialize state.",
    ))
    if os.environ.get("OPENDL_TOKEN"):
        checks.append(Check("daemon_token", "ok", "provided via OPENDL_TOKEN (value hidden)"))
    elif os.path.exists(token_path):
        mode = oct(os.stat(token_path).st_mode & 0o777)
        checks.append(Check("daemon_token", "ok", f"token file exists at {token_path} with mode {mode}"))
    else:
        checks.append(Check(
            "daemon_token", "warn", "no daemon token found yet",
            "Start `opendl web` once or set OPENDL_TOKEN in your environment.",
        ))
    if download_dir:
        checks.append(_writable_dir(os.path.abspath(os.path.expanduser(download_dir)), "download_dir"))
    checks.append(_binary("aria2c"))
    checks.append(_binary("yt-dlp"))
    checks.append(_qbittorrent_check())
    try:
        import rich  # noqa: F401
        checks.append(Check("rich_tui", "ok", "Rich installed; full TUI available"))
    except ImportError:
        checks.append(Check("rich_tui", "warn", "Rich not installed", "Install with: pip install 'opendl[tui]'"))
    try:
        import fastmcp  # noqa: F401
        checks.append(Check("mcp", "ok", "FastMCP installed; MCP server available"))
    except ImportError:
        checks.append(Check("mcp", "warn", "FastMCP not installed", "Install with: pip install 'opendl[mcp]'"))

    summary = {
        "ok": sum(c.status == "ok" for c in checks),
        "warn": sum(c.status == "warn" for c in checks),
        "fail": sum(c.status == "fail" for c in checks),
    }
    return {"version": __version__, "summary": summary, "checks": [asdict(c) for c in checks]}


def format_doctor(report: dict) -> str:
    icons = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL"}
    lines = [f"OpenDL doctor — version {report['version']}"]
    for check in report["checks"]:
        lines.append(f"[{icons[check['status']]}] {check['name']}: {check['detail']}")
        if check["action"]:
            lines.append(f"       -> {check['action']}")
    s = report["summary"]
    lines.append(f"Summary: {s['ok']} ok, {s['warn']} warnings, {s['fail']} failures")
    return "\n".join(lines)
