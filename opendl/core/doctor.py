"""First-run and environment diagnostics for OpenDL.

The doctor is intentionally dependency-free and read-mostly: it may create the
state directory when asked to verify write access, but it never starts a
download, changes credentials, or prints secret values.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import sys
import sysconfig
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
    status: str  # ok | info | warn | fail
    detail: str
    action: str = ""


def _cli_path_check() -> Check:
    path = shutil.which("opendl")
    if path:
        return Check("cli_path", "ok", f"found at {path}")
    # The console script for *this* interpreter lives in its scripts dir:
    # <venv>/bin (or <venv>\Scripts on Windows) inside a virtualenv, the
    # user site scripts dir for `pip install --user`, etc. Report that real
    # location instead of guessing ~/.local/bin, which is wrong in a venv.
    in_venv = sys.prefix != sys.base_prefix
    if in_venv:
        scripts_dir = sysconfig.get_path("scripts") or ""
    elif os.name == "nt":
        scripts_dir = sysconfig.get_path("scripts", "nt_user") or sysconfig.get_path("scripts") or ""
    else:
        scripts_dir = sysconfig.get_path("scripts", "posix_user") or sysconfig.get_path("scripts") or ""
    exe_name = "opendl.exe" if os.name == "nt" else "opendl"
    exe_path = os.path.join(scripts_dir, exe_name) if scripts_dir else ""
    python_cmd = "python" if os.name == "nt" else "python3"
    if exe_path and os.path.isfile(exe_path):
        detail = f"installed at {exe_path} but {scripts_dir} is not on PATH"
        if in_venv:
            hint = (
                f"Activate the virtualenv at {sys.prefix}, add {scripts_dir} to your PATH, "
                f"or run `{python_cmd} -m opendl web`."
            )
        else:
            hint = f"Add {scripts_dir} to your PATH (or run `{python_cmd} -m opendl web`)."
        return Check("cli_path", "warn", detail, hint)
    if scripts_dir:
        hint = f"Add {scripts_dir} to your PATH (or run `{python_cmd} -m opendl web`)."
    elif os.name == "nt":
        hint = "Add Python's Scripts folder to your User PATH (or run `python -m opendl web`)."
    else:
        hint = f"Add your Python scripts folder to your PATH (or run `{python_cmd} -m opendl web`)."
    return Check("cli_path", "warn", "`opendl` command is not on PATH", hint)


def _binary(name: str, *, optional_note: str = "", env_var: str | None = None) -> Check:
    path = shutil.which(name)
    if path:
        return Check(name, "ok", f"found at {path}")
    hint = f"Install {name} or set {env_var}." if env_var else (optional_note or f"Optional: install {name} if you need this backend.")
    return Check(name, "info", "not installed (optional)", hint)


def _ytdlp_check() -> Check:
    path = shutil.which("yt-dlp") or shutil.which("youtube-dl")
    if path:
        return Check("yt-dlp", "ok", f"found at {path}")
    if importlib.util.find_spec("yt_dlp") is not None:
        return Check(
            "yt-dlp",
            "info",
            "Python module `yt_dlp` installed, but `yt-dlp` binary is not on PATH",
            "Add your Python Scripts/bin folder to PATH so `--backend ytdlp` can invoke it.",
        )
    return Check(
        "yt-dlp",
        "info",
        "not installed (optional)",
        'Optional: install with `pip install "opendl-cli[ytdlp]"` for video/audio sites.',
    )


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
            "info",
            f"Web UI not reachable at {base} (optional)",
            "Only needed if you use `--backend qbittorrent` (enable qBittorrent Web UI or set OPENDL_QBITTORRENT_URL).",
        )
    if not user or not password:
        return Check(
            "qbittorrent",
            "info",
            f"Web UI reachable at {base}, credentials not configured",
            "Set OPENDL_QBITTORRENT_USER and OPENDL_QBITTORRENT_PASS if you want to use `--backend qbittorrent`.",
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
    checks.append(_cli_path_check())
    checks.append(_writable_dir(state_dir, "state_dir"))
    checks.append(Check(
        "database",
        "ok" if os.path.exists(db_path) else "info",
        db_path if os.path.exists(db_path) else f"will be created at {db_path}",
        "" if os.path.exists(db_path) else "Created automatically on first run.",
    ))
    if os.environ.get("OPENDL_TOKEN"):
        checks.append(Check("daemon_token", "ok", "provided via OPENDL_TOKEN (value hidden)"))
    elif os.path.exists(token_path):
        mode = oct(os.stat(token_path).st_mode & 0o777)
        checks.append(Check("daemon_token", "ok", f"token file exists at {token_path} with mode {mode}"))
    else:
        checks.append(Check(
            "daemon_token", "info", "not created yet",
            "Created automatically the first time you run `opendl web` or `opendl token`.",
        ))
    if download_dir:
        checks.append(_writable_dir(os.path.abspath(os.path.expanduser(download_dir)), "download_dir"))
    checks.append(_binary("aria2c", optional_note="Optional: install aria2c for BitTorrent/magnet/Metalink/FTP downloads."))
    checks.append(_ytdlp_check())
    checks.append(_qbittorrent_check())
    if importlib.util.find_spec("rich") is not None:
        checks.append(Check("rich_tui", "ok", "Rich installed; full TUI available"))
    else:
        checks.append(Check(
            "rich_tui", "info", "Rich not installed (optional)",
            'Optional: install with `pip install "opendl-cli[tui]"` for the full TUI.',
        ))
    if importlib.util.find_spec("fastmcp") is not None:
        checks.append(Check("mcp", "ok", "FastMCP installed; MCP server available"))
    else:
        checks.append(Check(
            "mcp", "info", "FastMCP not installed (optional)",
            'Optional: install with `pip install "opendl-cli[mcp]"` for AI-agent MCP support.',
        ))

    summary = {
        "ok": sum(c.status == "ok" for c in checks),
        "info": sum(c.status == "info" for c in checks),
        "warn": sum(c.status == "warn" for c in checks),
        "fail": sum(c.status == "fail" for c in checks),
    }
    return {"version": __version__, "summary": summary, "checks": [asdict(c) for c in checks]}


def format_doctor(report: dict) -> str:
    icons = {"ok": "OK  ", "info": "INFO", "warn": "WARN", "fail": "FAIL"}
    lines = [f"OpenDL doctor — version {report['version']}"]
    for check in report["checks"]:
        lines.append(f"[{icons[check['status']]}] {check['name']}: {check['detail']}")
        if check["action"]:
            lines.append(f"       -> {check['action']}")
    s = report["summary"]
    info_n = s.get("info", 0)
    lines.append(f"Summary: {s['ok']} ok, {info_n} optional/info, {s['warn']} warnings, {s['fail']} failures")
    if s["fail"] > 0:
        lines.append("Status: Fix the [FAIL] item(s) above before running OpenDL.")
    elif s["warn"] > 0:
        lines.append("Status: Core is ready — review the [WARN] item(s) above for the best experience.")
    else:
        lines.append("Status: Ready to use! Run `opendl web` to open the dashboard.")
    return "\n".join(lines)
