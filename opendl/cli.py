"""OpenDL command-line interface."""
from __future__ import annotations

import argparse
import datetime
import difflib
import json
import os
import re
import secrets
import sys
import threading
import time
from typing import Optional

from . import __version__
from .core import DownloadManager, aria2c_available, default_db_path, default_state_dir, ytdlp_available
from .core.errors import format_user_error, format_user_success
from .core.model import Queue, Schedule, Status
from .core.metrics import render_job_metrics
from .core.net import format_bytes, format_eta, parse_bytes, redact_url

OUTPUT_SCHEMA_VERSION = 1
BACKENDS = ["auto", "http", "native", "hls", "aria2", "ytdlp", "yt-dlp", "qbittorrent", "qb"]


def _explicit_dir(args) -> Optional[str]:
    return getattr(args, "output", None) or getattr(args, "download_dir", None) or None


def _resolve_dir(args) -> str:
    return _explicit_dir(args) or "."


def _token_lookup_dir(args) -> str:
    explicit_db = getattr(args, "db", None) or None
    if explicit_db:
        return os.path.dirname(os.path.abspath(os.path.expanduser(explicit_db))) or "."
    return default_state_dir()


def _mgr(args) -> DownloadManager:
    max_conc = getattr(args, "max_concurrent", None)
    conns = getattr(args, "connections", None)
    backend = getattr(args, "backend", None)
    raw_lim = getattr(args, "max_download_limit", None)
    speed_lim = parse_bytes(raw_lim) if raw_lim is not None else None
    auto_cat = getattr(args, "auto_categorize", None)
    if auto_cat is None and getattr(args, "no_categorize", False):
        auto_cat = False
    explicit_dir = _explicit_dir(args)
    explicit_db = getattr(args, "db", None) or None
    # State (DB/key/token) stays in the central per-user state directory even
    # when -o/--output/--download-dir selects a different download folder.
    db_path = explicit_db or default_db_path()
    proxy_mode = getattr(args, "proxy_mode", None)
    proxy_url = getattr(args, "proxy", None)
    if proxy_url is not None:
        low_p = proxy_url.strip().lower()
        if low_p in ("direct", "none", "off"):
            proxy_mode = "direct"
            proxy_url = ""
        elif low_p == "system":
            proxy_mode = "system"
            proxy_url = ""
        else:
            proxy_mode = proxy_mode or "custom"
    mgr = DownloadManager(
        download_dir=explicit_dir,
        db_path=db_path,
        max_concurrent=max_conc,
        default_connections=conns,
        backend=backend,
        speed_limit=speed_lim,
        auto_categorize=auto_cat,
        proxy_mode=proxy_mode,
        proxy_url=proxy_url,
    )
    domain_limits = list(getattr(args, "domain_limit", None) or []) + list(getattr(args, "sub_domain_limit", None) or [])
    auths = list(getattr(args, "auth", None) or []) + list(getattr(args, "sub_auth", None) or [])
    if domain_limits:
        from .extras import DomainRateLimiter
        limiter = mgr.domain_limiter or DomainRateLimiter()
        for spec in domain_limits:
            domain, _, rate = spec.partition("=")
            if domain and rate:
                try:
                    limiter.set(domain, parse_bytes(rate))
                except ValueError:
                    pass
        mgr.domain_limiter = limiter
    if auths:
        from .extras.integrations import DomainAuth
        auth = mgr.auth or DomainAuth()
        for spec in auths:
            domain, _, creds = spec.partition("=")
            user, sep, password = creds.partition(":")
            if domain and sep:
                auth.add_basic(domain, user, password)
        mgr.auth = auth
    return mgr


def _download_opts(args):
    """Resolve --checksum/--checksum-type/--retries from global or subcommand flags."""
    return (
        getattr(args, "checksum", None),
        getattr(args, "checksum_type", "sha256"),
        getattr(args, "retries", 3),
    )


def _read_batch(path: str) -> list:
    urls = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


def _json(obj, version1=False):
    out = {"ok": True, "schema": "opendl.v1", "version": OUTPUT_SCHEMA_VERSION, "data": obj} if version1 else obj
    print(json.dumps(out, ensure_ascii=False, indent=2))


def _print_ls(jobs: list) -> None:
    if sys.stdout.isatty():
        try:
            from rich.console import Console
            from rich.table import Table
            from rich.text import Text
            table = Table(header_style="bold cyan", border_style="bright_black", expand=False)
            table.add_column("ID", style="dim", no_wrap=True)
            table.add_column("File", max_width=34, overflow="ellipsis")
            table.add_column("Status", no_wrap=True)
            table.add_column("Progress", justify="right", no_wrap=True)
            table.add_column("Speed", justify="right", no_wrap=True)
            table.add_column("Size", justify="right", no_wrap=True)
            table.add_column("Info", max_width=32, overflow="ellipsis")
            colors = {"completed": "green", "active": "cyan", "queued": "yellow",
                      "paused": "magenta", "failed": "red", "canceled": "grey50"}
            for j in jobs:
                st = j["status"]
                speed = f"{format_bytes(j['speed'])}/s" if j["speed"] else "-"
                size = format_bytes(j["total"]) if j["total"] else "-"
                info = j.get("error") or j.get("category") or "-"
                table.add_row(
                    j["id"],
                    j.get("filename") or j.get("url", ""),
                    Text(st, style=colors.get(st, "white")),
                    f"{j['progress']:.1f}%",
                    speed,
                    size,
                    info,
                )
            Console().print(table)
            return
        except Exception:
            pass
    print(f"{'ID':<18}{'FILENAME':<28}{'STATUS':<11}{'PROG':>7} {'SPEED':>11} {'SIZE':>10}  INFO")
    for j in jobs:
        fn = (j["filename"] or "")[:26]
        speed = f"{format_bytes(j['speed'])}/s" if j["speed"] else "-"
        size = format_bytes(j["total"]) if j["total"] else "-"
        info = (j.get("error") or j.get("category") or "")[:30]
        print(f"{j['id']:<18}{fn:<28}{j['status']:<11}{j['progress']:>6}% {speed:>11} {size:>10}  {info}")


def _tty_progress(stop_ev: threading.Event, mgr: DownloadManager, url_label: str):
    """Lightweight single-line progress indicator for `opendl fetch` in interactive TTYs."""
    enc = getattr(sys.stderr, "encoding", None) or "utf-8"
    try:
        "↓".encode(enc)
        arrow = "↓"
    except Exception:
        arrow = "v"
    while not stop_ev.is_set():
        try:
            active = [j for j in mgr.list() if j.status == Status.ACTIVE]
            if active:
                j = active[-1]
                pct = f"{j.progress:5.1f}%" if j.total else "..."
                spd = f"{format_bytes(j.speed)}/s" if j.speed else "-"
                eta = format_eta((j.total - j.downloaded) / j.speed) if (j.total and j.speed > 0) else "-"
                line = f"\r  {arrow} {j.filename or url_label}  {pct}  {format_bytes(j.downloaded)}/{format_bytes(j.total) if j.total else '?'}  {spd}  ETA {eta}   "
                sys.stderr.write(line[:110])
                sys.stderr.flush()
        except Exception:
            pass
        stop_ev.wait(0.25)
    sys.stderr.write("\r" + " " * 112 + "\r")
    sys.stderr.flush()


class _FriendlyArgumentParser(argparse.ArgumentParser):
    """Format CLI syntax errors with plain-language what / why / next-step text."""

    def error(self, message: str) -> None:  # type: ignore[override]
        m = re.search(r"invalid choice: '([^']+)' \(choose from ([^)]+)\)", message)
        if m:
            bad = m.group(1)
            raw_choices = [c.strip().strip("'") for c in m.group(2).split(",")]
            matches = difflib.get_close_matches(bad, raw_choices, n=2, cutoff=0.4)
            suggestion = f"Did you mean: {', '.join(f'`opendl {c}`' for c in matches)}? " if matches else ""
            why = f"'{bad}' is not a valid command or option value in OpenDL {__version__}."
            nxt = f"{suggestion}Run `opendl --help` to see all available commands."
            formatted = format_user_error(f"Unknown command or value '{bad}'.", why, nxt)
        else:
            formatted = format_user_error(
                "Invalid command arguments.",
                message,
                f"Run `{self.prog} --help` to see valid usage and examples.",
            )
        sys.stderr.write(formatted + "\n")
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _FriendlyArgumentParser(prog="opendl", description="OpenDL — download manager for humans and AI agents (CLI, Web, TUI, MCP)")
    p.add_argument("--version", action="store_true", help="print version and exit")
    p.add_argument("--output", "-o", default=None, help="download directory")
    p.add_argument("--download-dir", default=None)
    p.add_argument("--db", default=None, help="SQLite db path (default: centralized opendl.db)")
    p.add_argument("--max-concurrent", type=int, default=argparse.SUPPRESS,
                   help="max concurrent active jobs (default: preserved in DB or 4)")
    p.add_argument("--connections", type=int, default=argparse.SUPPRESS, help="max connections per server (default: saved or 4)")
    def add_categorize_flags(sp):
        sp.add_argument("--categorize", dest="auto_categorize", action="store_true",
                        default=argparse.SUPPRESS,
                        help="sort downloads into category subfolders (default: off)")
        sp.add_argument("--no-categorize", dest="auto_categorize", action="store_false",
                        default=argparse.SUPPRESS,
                        help="keep downloads in the selected download folder (default)")

    p.add_argument("--max-download-limit", default=argparse.SUPPRESS, help="global speed limit e.g. 500K, 2M, 0")
    p.add_argument("--backend", default=argparse.SUPPRESS, choices=BACKENDS)
    add_categorize_flags(p)
    p.add_argument("--proxy-mode", default=argparse.SUPPRESS, choices=["system", "direct", "custom"],
                   help="proxy mode: system (default), direct, or custom")
    p.add_argument("--proxy", default=argparse.SUPPRESS, help="proxy URL (e.g. socks5://127.0.0.1:20315 or http://host:port) or 'direct'/'system'")
    p.add_argument("--domain-limit", action="append", default=[], metavar="DOMAIN=RATE",
                   help="per-domain speed limit in bytes/sec (repeatable)")
    p.add_argument("--auth", action="append", default=[], metavar="DOMAIN=USER:PASS",
                   help="per-domain HTTP basic auth (repeatable)")
    p.add_argument("--retries", type=int, default=argparse.SUPPRESS,
                   help="retry count for add/fetch (default: 3)")
    p.add_argument("--checksum", default=argparse.SUPPRESS,
                   help="expected checksum for add/fetch")
    p.add_argument("--checksum-type", default=argparse.SUPPRESS,
                   choices=["sha256", "sha1", "md5", "sha512"],
                   help="checksum algorithm (default: sha256)")
    sub = p.add_subparsers(dest="command")

    def common(sp):
        sp.add_argument("--output-version", type=int, default=0)
        sp.add_argument("--json", action="store_true")

    def add_mgr_overrides(sp):
        sp.add_argument("--output", "-o", default=argparse.SUPPRESS, help="download directory")
        sp.add_argument("--db", default=argparse.SUPPRESS, help="SQLite db path")
        sp.add_argument("--max-concurrent", type=int, default=argparse.SUPPRESS)
        sp.add_argument("--connections", type=int, default=argparse.SUPPRESS)
        sp.add_argument("--max-download-limit", default=argparse.SUPPRESS)
        sp.add_argument("--backend", default=argparse.SUPPRESS, choices=BACKENDS)
        add_categorize_flags(sp)
        sp.add_argument("--proxy-mode", default=argparse.SUPPRESS, choices=["system", "direct", "custom"])
        sp.add_argument("--proxy", default=argparse.SUPPRESS)
        sp.add_argument("--domain-limit", dest="sub_domain_limit", action="append", default=argparse.SUPPRESS)
        sp.add_argument("--auth", dest="sub_auth", action="append", default=argparse.SUPPRESS)

    def add_post_opts(sp):
        sp.add_argument("--extract", action="store_true", help="extract the archive after download")
        sp.add_argument("--move-to", default=None, help="move the finished file to this directory")
        sp.add_argument("--rename-to", default=None, help="rename the finished file (filename only)")
        sp.add_argument("--post-hook", default=None, help="shell command to run after download (OPENDL_FILE is set)")
        sp.add_argument("--webhook", default=None, help="POST a JSON completion notification to this URL")
        sp.add_argument("--data", default=None, help="send an HTTP POST request with this body payload")
        sp.add_argument("--browser-headers", action="store_true", help="include browser-fidelity Sec-Fetch-* headers")

    a = sub.add_parser("add", aliases=["get"], help="add URL(s) to the queue")
    a.add_argument("urls", nargs="*")
    a.add_argument("--batch", "-b")
    a.add_argument("--confirm", action="store_true")
    a.add_argument("--wait", action="store_true", help="start manager and wait until added jobs complete")
    a.add_argument("--no-start", action="store_true", help="queue only without auto-starting the background daemon")
    a.add_argument("--sequential", "--seq", action="store_true", help="download added jobs one by one (concurrency=1)")
    a.add_argument("--queue", default="default")
    a.add_argument("--priority", type=int, default=0)
    a.add_argument("--checksum", default=argparse.SUPPRESS)
    a.add_argument("--checksum-type", default=argparse.SUPPRESS, choices=["sha256", "sha1", "md5", "sha512"])
    a.add_argument("--retries", type=int, default=argparse.SUPPRESS)
    a.add_argument("--category", default=None)
    a.add_argument("--on-duplicate", default=None, choices=["smart", "resume", "skip", "rename", "overwrite", "error"],
                   help="duplicate URL policy (default: configured policy / smart)")
    a.add_argument("--aria2-arg", action="append", default=[], metavar="ARG",
                   help="extra aria2c argument for torrents (repeatable)")
    add_post_opts(a)
    add_mgr_overrides(a)
    common(a)

    ls = sub.add_parser("ls", help="list downloads")
    ls.add_argument("--status", default=None)
    ls.add_argument("--queue", default=None)
    add_mgr_overrides(ls)
    common(ls)

    for name in ("pause", "resume", "cancel"):
        sp = sub.add_parser(name)
        sp.add_argument("ids", nargs="*")
        add_mgr_overrides(sp)
        common(sp)
    w = sub.add_parser("wait")
    w.add_argument("ids", nargs="*")
    add_mgr_overrides(w)
    common(w)

    rm = sub.add_parser("rm")
    rm.add_argument("ids", nargs="+")
    rm.add_argument("--purge", action="store_true")
    add_mgr_overrides(rm)
    common(rm)

    lim = sub.add_parser("limit")
    lim.add_argument("id")
    lim.add_argument("bytes_per_sec", help="bytes/sec or human value like 500K, 2M, 0")
    add_mgr_overrides(lim)
    common(lim)

    rf = sub.add_parser("refresh")
    rf.add_argument("id")
    rf.add_argument("url", nargs="?", default=None)
    add_mgr_overrides(rf)
    common(rf)

    f = sub.add_parser("fetch", help="download now (also records the job)")
    f.add_argument("urls", nargs="*")
    f.add_argument("--batch", "-b", help="read URLs one per line from file (sequentially)")
    f.add_argument("--checksum", default=argparse.SUPPRESS)
    f.add_argument("--checksum-type", default=argparse.SUPPRESS, choices=["sha256", "sha1", "md5", "sha512"])
    a_f_ret = f.add_argument("--retries", type=int, default=argparse.SUPPRESS)
    _ = a_f_ret
    f.add_argument("--category", default=None)
    f.add_argument("--on-duplicate", default=None, choices=["smart", "resume", "skip", "rename", "overwrite", "error"],
                   help="duplicate URL policy (default: configured policy / smart)")
    f.add_argument("--aria2-arg", action="append", default=[], metavar="ARG",
                   help="extra aria2c argument for torrents (repeatable)")
    add_post_opts(f)
    add_mgr_overrides(f)
    common(f)

    srv = sub.add_parser("server", help="run headless daemon")
    web = sub.add_parser("web", help="run daemon + web dashboard")
    for _p in (web, srv):
        _p.add_argument("--port", type=int, default=None)
        _p.add_argument("--host", default="127.0.0.1")
        _p.add_argument("--token", default=None)
        _p.add_argument("--cert", default=None, help="TLS certificate file (enables HTTPS)")
        _p.add_argument("--key", default=None, help="TLS private key file")
        _p.add_argument("--allow-remote", action="store_true", default=False,
                        help="allow non-loopback bind (requires --cert TLS)")
        _p.add_argument("--allow-exec-hooks", action="store_true",
                        default=os.environ.get("OPENDL_ALLOW_EXEC_HOOKS", "").strip().lower() in ("1", "true", "yes", "on"),
                        help="allow setting queue shell hooks and raw aria2_args via daemon API (off by default)")
        add_mgr_overrides(_p)
    web.add_argument("--no-open", action="store_true",
                     help="do not open the dashboard in the default browser (also OPENDL_NO_BROWSER=1)")
    srv.add_argument("action", nargs="?", default="start", choices=["start", "status", "stop"])
    srv.add_argument("urls", nargs="*")
    common(srv)

    q = sub.add_parser("queue")
    add_mgr_overrides(q)
    common(q)
    qsub = q.add_subparsers(dest="qaction")
    qa = qsub.add_parser("add")
    qa.add_argument("name")
    qa.add_argument("--concurrency", type=int, default=4)
    qa.add_argument("--speed-limit", default="0", help="bytes/sec or human value like 500K, 2M, 0")
    add_mgr_overrides(qa)
    common(qa)
    qls = qsub.add_parser("ls")
    add_mgr_overrides(qls)
    common(qls)

    sch = sub.add_parser("schedule")
    add_mgr_overrides(sch)
    ssub = sch.add_subparsers(dest="saction")
    sa = ssub.add_parser("add")
    sa.add_argument("--kind", default="at", choices=["at", "daily", "weekly", "interval"])
    sa.add_argument("--at", default=None)
    sa.add_argument("--interval", type=int, default=0)
    sa.add_argument("--target", default="default")
    sa.add_argument("--url", default=None)
    sa.add_argument("--queue", default="default")
    sa.add_argument("--start", default=None)
    sa.add_argument("--stop", default=None)
    sa.add_argument("--days", default=None)
    sa.add_argument("--tz", default="local", help="IANA timezone (default: local)")
    add_mgr_overrides(sa)
    sls = ssub.add_parser("ls")
    add_mgr_overrides(sls)
    sd = ssub.add_parser("rm")
    sd.add_argument("id")
    add_mgr_overrides(sd)

    mcp = sub.add_parser("mcp", help="run OpenDL MCP server (stdio or --http)")
    mcp.add_argument("rest", nargs=argparse.REMAINDER)

    svc = sub.add_parser("service", help="print user-service snippets (not auto-installed)")
    svc.add_argument("--name", default="opendl")
    svc.add_argument("--root", default="Downloads")
    svc.add_argument("--port", type=int, default=8000)
    svc.add_argument("--install", action="store_true", help="write systemd user unit / Windows script (not auto-start)")
    svc.add_argument("--dest-dir", default=None)
    svc.add_argument("--token", default="CHANGE_ME")

    conn = sub.add_parser("connect", help="connect to a remote OpenDL daemon/MCP (token + http; tunnel SSH)")
    conn.add_argument("host")
    conn.add_argument("--token", default=None)
    conn.add_argument("--local-port", type=int, default=None)
    conn.add_argument("--ssh-user", default=None)
    conn.add_argument("--ssh-port", type=int, default=22)
    conn.add_argument("--start-tunnel", action="store_true", help="start the SSH tunnel in the background")

    metp = sub.add_parser("metrics", help="render Prometheus-style metrics")
    add_mgr_overrides(metp)
    logp = sub.add_parser("log", help="recent events")
    logp.add_argument("-n", type=int, default=20)
    logp.add_argument("--json", action="store_true")
    add_mgr_overrides(logp)
    cfgp = sub.add_parser("config")
    add_mgr_overrides(cfgp)
    snailp = sub.add_parser("snail", help="toggle or set 1-click Snail Mode background throttle")
    snailp.add_argument("state", nargs="?", default="toggle", choices=["on", "off", "toggle"])
    snailp.add_argument("--speed", default=None, help="override Snail Mode speed limit (e.g. 50K, 128K)")
    add_mgr_overrides(snailp)
    modep = sub.add_parser("mode", help="set traffic usage profile (high, medium, low, snail)")
    modep.add_argument("profile", choices=["high", "medium", "low", "snail"])
    add_mgr_overrides(modep)
    nhp = sub.add_parser("native-host", help="run browser extension Native Messaging stdio host, print manifest, or install")
    nhp.add_argument("--manifest", choices=["chrome", "chromium", "edge", "brave", "firefox"], default=None,
                     help="print native messaging host manifest JSON instead of running stdio loop")
    nhp.add_argument("--install", choices=["all", "chrome", "chromium", "edge", "brave", "firefox"], default=None,
                     help="install native messaging host manifest and launcher for the current user")
    nhp.add_argument("--extension-id", action="append", default=[],
                     help="allowed browser extension ID (optional; defaults to OpenDL's pinned extension ID)")
    nhp.add_argument("--daemon-url", default=None, help="explicit loopback daemon URL (default: auto-discover)")
    nhp.add_argument("--token", default=None, help="explicit daemon bearer token (default: auto-discover)")
    nhp.add_argument("--no-auto-start", action="store_true",
                     help="do not auto-launch the daemon if offline")
    add_mgr_overrides(nhp)
    setupp = sub.add_parser("setup", help="interactive setup wizard (autostart, extras, download folder, browser auto-wake)")
    setupp.add_argument("--json", action="store_true")
    setupp.add_argument("--yes", "-y", action="store_true", help="non-interactive mode using sane defaults (for CI/agents)")
    setupp.add_argument("--reset", action="store_true", help="ignore saved setup choices and prompt with defaults")
    setupp.add_argument("--skip-extras", action="store_true", help="skip checking/installing optional extras")
    setupp.add_argument("--skip-browsers", action="store_true", help="skip registering browser native-messaging manifests")
    setupp.add_argument("--extension-id", action="append", default=[],
                        help="optional extra Chrome/Chromium extension ID(s) to allow")
    add_mgr_overrides(setupp)
    autop = sub.add_parser("autostart", help="manage optional OS autostart for the loopback port-1700 daemon")
    autop.add_argument("action", nargs="?", default="status", choices=["enable", "disable", "status"])
    autop.add_argument("--port", type=int, default=1700)
    autop.add_argument("--run-now", action="store_true", help="start the service immediately after enabling")
    autop.add_argument("--dry-run", action="store_true", help="preview service file without modifying the OS")
    autop.add_argument("--json", action="store_true")
    add_mgr_overrides(autop)
    uninstp = sub.add_parser("uninstall", help="remove autostart service, browser integration, and optionally state files")
    uninstp.add_argument("--purge-state", action="store_true", help="also delete the OpenDL state directory (DB, logs, token)")
    uninstp.add_argument("--yes", "-y", action="store_true", help="confirm destructive actions without prompting")
    uninstp.add_argument("--dry-run", action="store_true", help="show what would be removed without changing anything")
    uninstp.add_argument("--json", action="store_true")
    add_mgr_overrides(uninstp)
    tokp = sub.add_parser("token", help="show active daemon token file or generate a new token")
    tokp.add_argument("--new", action="store_true", help="always print a newly generated token")
    add_mgr_overrides(tokp)
    stp = sub.add_parser("status")
    add_mgr_overrides(stp)
    tui = sub.add_parser("tui")
    tui.add_argument("--interval", type=float, default=1.0)
    tui.add_argument("--host", default=None, help="connect TUI to a running `opendl web`/`opendl server` daemon")
    tui.add_argument("--token", default=None)
    add_mgr_overrides(tui)
    doc = sub.add_parser("doctor", help="diagnose first-run setup, backends, state, and permissions")
    doc.add_argument("--json", action="store_true")
    add_mgr_overrides(doc)
    upd = sub.add_parser("update", help="check for a newer OpenDL release (install only with --install)")
    upd.add_argument("--install", action="store_true", help="upgrade OpenDL cleanly (refuses while downloads are active)")
    upd.add_argument("--dry-run", action="store_true", help="preview the upgrade command without running it")
    upd.add_argument("--json", action="store_true")
    add_mgr_overrides(upd)
    tel = sub.add_parser("telemetry", help="show opt-in telemetry status")
    tel.add_argument("--json", action="store_true")
    sub.add_parser("version")
    return p


def _collect_meta(args) -> dict:
    post = {}
    if getattr(args, "extract", False):
        post["extract"] = True
    if getattr(args, "move_to", None):
        post["move_to"] = args.move_to
    if getattr(args, "rename_to", None):
        post["rename_to"] = args.rename_to
    if getattr(args, "post_hook", None):
        post["hook"] = args.post_hook
    meta: dict = {}
    if post:
        meta["post_process"] = post
    if getattr(args, "webhook", None):
        meta["webhook"] = args.webhook
    if getattr(args, "aria2_arg", None):
        meta["aria2_args"] = list(args.aria2_arg)
    if getattr(args, "data", None) is not None:
        meta["method"] = "POST"
        meta["post_data"] = args.data
    if getattr(args, "browser_headers", False):
        meta["browser_headers"] = True
    return meta


def _resolved_db_path(args) -> str:
    explicit_db = getattr(args, "db", None) or None
    if explicit_db:
        return os.path.abspath(os.path.expanduser(explicit_db))
    return default_db_path()


def main(argv: Optional[list] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "mcp":
        from .mcp.server import main as mcp_main
        return mcp_main(raw_argv[1:])

    args = build_parser().parse_args(argv)
    if args.version or args.command == "version":
        print(f"opendl {__version__}")
        return 0
    if args.command is None:
        from .tui import run_tui
        from .web.daemon import discover_running_daemon
        from .web.remote import RemoteMgr
        live = discover_running_daemon(_resolved_db_path(args))
        if live:
            run_tui(RemoteMgr(live["url"], token=live.get("token")))
            return 0
        try:
            mgr = _mgr(args)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        mgr.start(allow_passive=True)
        try:
            run_tui(mgr)
        finally:
            mgr.stop()
            mgr.store.close()
        return 0

    cmd = args.command
    if cmd == "mcp":
        from .mcp.server import main as mcp_main
        forwarded = list(args.rest)
        if getattr(args, "db", None) and "--db" not in forwarded:
            forwarded = ["--db", args.db] + forwarded
        explicit_dir = _explicit_dir(args)
        if explicit_dir and "--root" not in forwarded:
            forwarded = ["--root", explicit_dir] + forwarded
        return mcp_main(forwarded)

    # Utility commands that do NOT need to touch/create opendl.db.
    if cmd == "doctor":
        from .core.doctor import format_doctor, run_doctor
        from .core.telemetry import record_event
        report = run_doctor(download_dir=_explicit_dir(args), db_path=_resolved_db_path(args))
        record_event("doctor_run")
        if args.json:
            _json(report)
        else:
            print(format_doctor(report))
        return 1 if report["summary"]["fail"] else 0

    if cmd == "update":
        from .core.telemetry import record_event
        from .core.updates import apply_update, check_for_update, write_update_cache
        result = check_for_update()
        record_event("update_checked")
        if result.get("error") is None and result.get("source") != "disabled":
            write_update_cache(result)
        if getattr(args, "install", False):
            inst = apply_update(
                db_path=_resolved_db_path(args),
                dry_run=bool(getattr(args, "dry_run", False)),
            )
            if args.json:
                _json({"check": result, "install": inst})
            elif inst.get("ok"):
                if inst.get("dry_run"):
                    print(f"Dry run: would run `{' '.join(inst['command'])}`")
                else:
                    msg = f"Done. Updated OpenDL from {inst['previous_version']} to {inst['version']}."
                    if inst.get("restarted_daemon"):
                        msg += " Background daemon restarted."
                    print(msg)
            else:
                print(inst.get("error") or "Update failed.", file=sys.stderr)
            return 0 if inst.get("ok") else 1
        if args.json:
            _json(result)
        elif result["error"]:
            print(format_user_error(
                "Could not check for OpenDL updates.",
                str(result["error"]),
                "Check your internet connection or retry later with `opendl update`.",
            ))
        elif result["update_available"]:
            print(f"OpenDL {result['latest']} is available (current {result['current']}).")
            if result["release_url"]:
                print(f"Release: {result['release_url']}")
            print("Run `opendl update --install` when no downloads are active (OpenDL never updates silently).")
        elif result.get("message"):
            print(result["message"])
        else:
            print(f"OpenDL {result['current']} is up to date.")
        return 0

    if cmd == "telemetry":
        from .core.telemetry import telemetry_enabled
        enabled = telemetry_enabled()
        result = {
            "enabled": enabled,
            "mode": "local-only" if enabled else "off",
            "network_upload": False,
            "enable_with": "OPENDL_TELEMETRY=1",
        }
        if args.json:
            _json(result)
        else:
            print("Telemetry: " + ("enabled (local-only, no upload)" if enabled else "off (default)"))
            print("Enable explicitly with OPENDL_TELEMETRY=1. URLs, filenames, tokens, and credentials are never recorded.")
        return 0

    if cmd == "token":
        from .web import daemon as web_daemon
        db_path = _resolved_db_path(args)
        tok_path = web_daemon.token_path_for_db(db_path)
        if getattr(args, "new", False):
            live = web_daemon.discover_running_daemon(db_path)
            if live and live.get("token"):
                from .web.remote import RemoteMgr
                try:
                    res = RemoteMgr(live["url"], token=live["token"])._post("/api/token_rotate", {})
                    if res.get("token"):
                        print(res["token"])
                        return 0
                except Exception as exc:
                    print(format_user_error(
                        "Could not rotate the running daemon token.",
                        str(exc),
                        "Check `opendl server status` or stop the daemon with `opendl server stop` before retrying.",
                    ), file=sys.stderr)
                    return 1
            print(web_daemon.ensure_token_at(tok_path, secrets.token_hex(18)))
            return 0
        print(web_daemon.read_token_at(tok_path) or web_daemon.ensure_token_at(tok_path))
        return 0

    if cmd == "setup":
        from .core.setup import run_setup
        db_path = _resolved_db_path(args)
        state_dir = _token_lookup_dir(args)
        res = run_setup(
            db_path=db_path,
            state_dir=state_dir,
            chrome_extension_ids=args.extension_id or None,
            assume_yes=bool(getattr(args, "yes", False)),
            reset=bool(getattr(args, "reset", False)),
            skip_extras_install=bool(getattr(args, "skip_extras", False)),
            skip_browser_register=bool(getattr(args, "skip_browsers", False)),
        )
        if getattr(args, "json", False):
            _json(res)
        else:
            print(format_user_success(f"Done. Downloads folder: {res['download_dir']}"))
            print(f"Autostart on login: {'enabled' if res['autostart_enabled'] else 'off (default)'}")
            print(f"Update preference: {res['update_policy']}")
            ext_info = res.get("extras") or {}
            if ext_info.get("already_installed"):
                print("Optional extras: all installed (Rich TUI, MCP server, yt-dlp).")
            elif ext_info.get("skipped"):
                print(f"Optional extras not installed yet: {ext_info.get('reason', '')}")
                if ext_info.get("next_step"):
                    print(f"  Install all features with: {ext_info['next_step']}")
            elif ext_info.get("error"):
                print(ext_info["error"], file=sys.stderr)
            elif ext_info.get("ok"):
                print("Optional extras: installed successfully.")
            browsers = ", ".join(sorted((res.get("browsers") or {}).get("installed", {}).keys()))
            if browsers:
                print(f"Browser auto-wake configured for: {browsers}")
            elif not getattr(args, "skip_browsers", False):
                print("Browser auto-wake: no browsers configured.")
            if (res.get("browsers") or {}).get("errors"):
                for b, err in res["browsers"]["errors"].items():
                    print(f"  warning ({b}): {err}", file=sys.stderr)
            if (res.get("autostart") or {}).get("error"):
                print(res["autostart"]["error"], file=sys.stderr)
            print("\nMCP client config snippet (add to Claude Desktop / Cursor / OpenCode):")
            print(res["mcp_config"])
        return 0 if res.get("ok") else 1

    if cmd == "autostart":
        from .core.autostart import autostart_status, disable_autostart, enable_autostart
        from .core.store import Store
        db_path = _resolved_db_path(args)
        state_dir = _token_lookup_dir(args)
        dry_run = bool(getattr(args, "dry_run", False))
        if args.action == "enable":
            res = enable_autostart(
                port=int(getattr(args, "port", 1700) or 1700),
                state_dir=state_dir,
                dry_run=dry_run,
                run_now=bool(getattr(args, "run_now", False)),
            )
            if res.get("ok") and not dry_run:
                auto_store = Store(db_path)
                try:
                    auto_store.set_setting("autostart_enabled", True)
                finally:
                    auto_store.close()
        elif args.action == "disable":
            res = disable_autostart(state_dir=state_dir, dry_run=dry_run)
            if res.get("ok") and not dry_run:
                auto_store = Store(db_path)
                try:
                    auto_store.set_setting("autostart_enabled", False)
                finally:
                    auto_store.close()
        else:
            res = autostart_status(state_dir=state_dir)
        if getattr(args, "json", False):
            _json(res)
        else:
            if args.action == "status":
                print(f"Autostart ({res['mechanism']}): {'enabled' if res['enabled'] else 'disabled'} — {res['detail']}")
            elif res.get("ok"):
                if dry_run:
                    print(f"Dry run ({res['platform']}): {res.get('definition_path') or res.get('removed')}")
                    if res.get("preview"):
                        print(res["preview"])
                elif args.action == "enable":
                    print(format_user_success(f"Done. Autostart enabled via {res['mechanism']}.", detail=str(res.get("definition_path") or "")))
                else:
                    print(format_user_success("Done. Autostart disabled and service definition removed."))
            else:
                print(res.get("error") or "; ".join(res.get("errors") or ["autostart operation failed"]), file=sys.stderr)
        return 0 if (args.action == "status" or res.get("ok")) else 1

    if cmd == "uninstall":
        from .core.uninstall import run_uninstall
        db_path = _resolved_db_path(args)
        state_dir = _token_lookup_dir(args)
        purge = bool(getattr(args, "purge_state", False))
        dry_run = bool(getattr(args, "dry_run", False))
        yes = bool(getattr(args, "yes", False))
        if purge and not dry_run and not yes:
            if not sys.stdin.isatty():
                print(format_user_error(
                    "Refusing to delete state directory without confirmation.",
                    "`--purge-state` permanently deletes your download history DB, logs, and token.",
                    "Re-run with `opendl uninstall --purge-state --yes` (or `--dry-run` first to preview).",
                ), file=sys.stderr)
                return 2
            try:
                ans = input(f"Delete all OpenDL state in {state_dir}? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = ""
            if ans not in ("y", "yes"):
                purge = False
        res = run_uninstall(db_path=db_path, state_dir=state_dir, purge_state=purge, dry_run=dry_run)
        if getattr(args, "json", False):
            _json(res)
        else:
            prefix = "Dry run — would remove" if dry_run else "Done. Cleaned up"
            print(f"{prefix}:")
            if res["daemon"].get("running"):
                print(f"  - Running daemon (PID {res['daemon'].get('pid')})")
            auto_rem = res["autostart"].get("removed") or []
            print(f"  - Autostart service: {', '.join(auto_rem) if auto_rem else 'none installed'}")
            b_rem = res["browser_integration"].get("removed_browsers") or []
            print(f"  - Browser integration: {', '.join(b_rem) if b_rem else 'none installed'}")
            if purge:
                print(f"  - State directory: {res['state']['path']}")
            else:
                print(f"  - State directory kept: {res['state']['path']} (pass `--purge-state` to remove)")
            print(f"Next step to remove the Python package itself: {res['next_command']}")
        return 0 if res.get("ok") else 1

    if cmd == "native-host":
        from .web.native_host import (
            generate_native_messaging_manifest,
            install_all_browsers,
            install_native_messaging_host,
            serve_native_host,
        )
        eids = args.extension_id if args.extension_id else None
        if args.manifest:
            try:
                _json(generate_native_messaging_manifest(args.manifest, extension_ids=eids))
                return 0
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
        if getattr(args, "install", None):
            try:
                if args.install == "all":
                    _json(install_all_browsers(chrome_extension_ids=eids))
                else:
                    _json(install_native_messaging_host(args.install, extension_ids=eids))
                return 0
            except Exception as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
        return serve_native_host(
            db_path=_resolved_db_path(args),
            daemon_url=args.daemon_url,
            token=args.token,
            auto_start=not getattr(args, "no_auto_start", False),
        )

    if cmd == "service":
        from .extras.integrations import write_service
        _json(write_service(
            name=args.name, root=args.root, port=args.port,
            dest_dir=args.dest_dir, token=args.token, dry_run=not args.install,
        ))
        return 0

    if cmd == "connect":
        from .extras.integrations import connect_remote
        info = connect_remote(
            args.host, token=args.token, local_port=args.local_port,
            ssh_user=args.ssh_user, ssh_port=args.ssh_port,
        )
        if args.local_port and args.start_tunnel and info.get("tunnel_command"):
            import shlex
            import subprocess
            try:
                argv_cmd = shlex.split(info["tunnel_command"], posix=(os.name != "nt"))
                proc = subprocess.Popen(argv_cmd)
                info["tunnel_pid"] = proc.pid
            except Exception as e:  # noqa
                info["tunnel_error"] = str(e)
        _json(info)
        return 0

    if cmd == "tui" and args.host:
        from .web.remote import RemoteMgr
        from .tui import run_tui
        tok = args.token or os.environ.get("OPENDL_TOKEN") or None
        if not tok:
            tok_path = os.path.join(_token_lookup_dir(args), "opendl.token")
            if os.path.exists(tok_path):
                with open(tok_path, encoding="utf-8") as f:
                    tok = f.read().strip() or None
        run_tui(RemoteMgr(args.host, token=tok), interval=args.interval)
        return 0

    if cmd == "server" and args.action == "stop":
        from .web.daemon import discover_running_daemon
        from .web.remote import RemoteMgr
        live = discover_running_daemon(_resolved_db_path(args))
        tok = args.token or os.environ.get("OPENDL_TOKEN") or None
        if not tok and live and live.get("token"):
            tok = live["token"]
        if not tok:
            tok_path = os.path.join(_token_lookup_dir(args), "opendl.token")
            if os.path.exists(tok_path):
                with open(tok_path, encoding="utf-8") as f:
                    tok = f.read().strip() or None
        if live and live.get("url") and (args.port is None or live.get("port") == args.port):
            target_url = live["url"]
        else:
            scheme = "https" if args.cert else "http"
            target_url = f"{scheme}://{args.host}:{args.port or 1700}"
        try:
            r = RemoteMgr(target_url, token=tok)
            res = r._post("/api/stop", {})
            print("stopped" if res.get("ok") else json.dumps(res))
            return 0
        except Exception as e:
            print(format_user_error(
                f"Could not stop the OpenDL daemon at {target_url}.",
                str(e),
                "Run `opendl server status` to check if the daemon is running.",
            ), file=sys.stderr)
            return 1

    try:
        mgr = _mgr(args)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    try:
        if cmd in ("add", "get"):
            batch_urls = []
            if args.batch:
                try:
                    batch_urls = _read_batch(args.batch)
                except OSError as e:
                    print(format_user_error(
                        f"Could not read batch file {args.batch!r}.",
                        str(e),
                        "Check that the file path exists and is readable, then retry `opendl add --batch <file>`.",
                    ), file=sys.stderr)
                    return 2
            urls = list(args.urls) + batch_urls
            seen, ordered = set(), []
            for u in urls:
                if u not in seen:
                    seen.add(u)
                    ordered.append(u)
            if not ordered:
                print(format_user_error(
                    "No URLs were provided.",
                    "`opendl add` needs at least one download URL or a `--batch <file>` list.",
                    "Example: `opendl add https://example.com/file.zip`",
                ), file=sys.stderr)
                return 2
            if args.confirm and not (args.json or args.output_version == 1):
                print("About to queue:", file=sys.stderr)
                for u in ordered:
                    print("  " + u, file=sys.stderr)
                try:
                    answer = input("Continue? [y/N] ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    answer = ""
                if answer not in ("y", "yes"):
                    print("aborted", file=sys.stderr)
                    return 1
            items = []
            added_ids = []
            meta = _collect_meta(args)
            checksum, checksum_type, retries = _download_opts(args)
            if getattr(args, "sequential", False):
                mgr.set_max_concurrent(1)
            raw_lim = getattr(args, "max_download_limit", None)
            explicit_job_limit = parse_bytes(raw_lim) if raw_lim is not None else 0
            explicit_dest_dir = _explicit_dir(args)
            dest_base = os.path.abspath(os.path.expanduser(explicit_dest_dir)) if explicit_dest_dir else mgr.download_dir
            for i, u in enumerate(ordered, 1):
                job = mgr.add(
                    u, queue=args.queue, priority=args.priority, checksum=checksum,
                    checksum_type=checksum_type, retries=retries, category=args.category,
                    dest_dir=explicit_dest_dir, connections=mgr.default_connections,
                    speed_limit=explicit_job_limit, backend=mgr.backend,
                    meta=meta or None,
                    on_duplicate=getattr(args, "on_duplicate", None) or "policy",
                )
                added_ids.append(job.id)
                act = getattr(job, "_duplicate_action", "queued")
                dup = bool(getattr(job, "_duplicate", False))
                final_dest = job.dest or os.path.join(dest_base, job.filename or "")
                items.append({
                    "input_index": i, "status": job.status.value, "action": act,
                    "duplicate": dup, "id": job.id, "filename": job.filename,
                    "dest": final_dest,
                })
                if not (args.json or args.output_version == 1):
                    print(f'Input {i}: {act} "{job.id}" {job.filename}')
                    print(f"Destination: {final_dest}")
            ok_wait = True
            from .web.daemon import discover_running_daemon
            from .web.remote import RemoteMgr
            live = discover_running_daemon(mgr.db_path)
            if getattr(args, "wait", False) and added_ids:
                if live:
                    ok_wait = RemoteMgr(live["url"], token=live.get("token")).wait(added_ids)
                else:
                    mgr.start(allow_passive=True)
                    try:
                        ok_wait = mgr.wait(added_ids)
                    finally:
                        mgr.stop()
                if not (args.json or args.output_version == 1):
                    for jid in added_ids:
                        done_job = mgr.get(jid)
                        if done_job and done_job.status == Status.COMPLETED:
                            print(format_user_success("Done.", detail=f"File: {done_job.dest or dest_base}"))
                        elif done_job and done_job.status == Status.FAILED:
                            print(format_user_error(
                                f"Download failed for {done_job.filename or jid}.",
                                str(done_job.error or "unknown error"),
                                f"Retry with `opendl resume {jid}` or inspect details with `opendl log -n 20`.",
                            ), file=sys.stderr)
            elif added_ids:
                json_mode = bool(args.json or args.output_version == 1)
                no_start = bool(getattr(args, "no_start", False)) or (
                    os.environ.get("OPENDL_NO_AUTOSTART", "").strip().lower() in ("1", "true", "yes", "on")
                )
                in_ci = os.environ.get("CI", "").strip().lower() in ("1", "true", "yes")
                if live:
                    if not json_mode:
                        print(f"Background daemon running at {live.get('url')} (PID {live.get('pid')}) — downloading now.")
                elif (not no_start) and (not in_ci) and sys.stdin.isatty():
                    from .web.native_host import _spawn_background_daemon
                    started_live = None
                    try:
                        _spawn_background_daemon(mgr.db_path)
                        deadline = time.monotonic() + 3.0
                        while time.monotonic() < deadline:
                            started_live = discover_running_daemon(mgr.db_path)
                            if started_live:
                                break
                            time.sleep(0.15)
                    except Exception:
                        started_live = None
                    if not json_mode:
                        if started_live:
                            print(
                                f"Started OpenDL background daemon at {started_live.get('url')} "
                                f"(PID {started_live.get('pid')}). Stop with: opendl server stop"
                            )
                        else:
                            print(format_user_error(
                                "Queued download, but the background daemon did not start automatically.",
                                "No running OpenDL daemon was detected within 3 seconds.",
                                "Run `opendl wait` to download now, or start the daemon with `opendl server start`.",
                            ), file=sys.stderr)
                elif not json_mode:
                    print(format_user_error(
                        "Download was queued, NOT started yet.",
                        "The OpenDL background daemon is not running (auto-start skipped in non-interactive/CI mode or with --no-start).",
                        "Run `opendl wait` (or `opendl add --wait <url>`) to download now, or start the daemon with `opendl server start`.",
                    ), file=sys.stderr)
            if args.json or args.output_version == 1:
                _json(items, version1=args.output_version == 1)
            return 0 if ok_wait else 1

        if cmd == "ls":
            jobs = [j.to_dict() for j in mgr.list(status=args.status, queue=args.queue)]
            if args.json or args.output_version == 1:
                _json(jobs, version1=args.output_version == 1)
                return 0
            _print_ls(jobs)
            return 0

        if cmd in ("pause", "resume", "cancel"):
            fn = {"pause": mgr.pause, "resume": mgr.resume, "cancel": mgr.cancel}[cmd]
            allowed = {
                "pause": (Status.QUEUED, Status.ACTIVE),
                "resume": (Status.PAUSED, Status.FAILED, Status.CANCELED),
                "cancel": (Status.QUEUED, Status.ACTIVE, Status.PAUSED),
            }[cmd]
            ids = args.ids or [j.id for j in mgr.list() if j.status in allowed]
            results = {i: fn(i) for i in ids}
            if args.json or args.output_version == 1:
                _json(results, version1=args.output_version == 1)
            else:
                for i, ok in results.items():
                    print(f"{cmd} {i}: {'ok' if ok else 'not found'}")
            return 0

        if cmd == "wait":
            from .web.daemon import discover_running_daemon
            from .web.remote import RemoteMgr
            live = discover_running_daemon(mgr.db_path)
            if live:
                ok = RemoteMgr(live["url"], token=live.get("token")).wait(args.ids or None)
            else:
                mgr.start(allow_passive=True)
                try:
                    ok = mgr.wait(args.ids or None)
                finally:
                    mgr.stop()
            if args.json or args.output_version == 1:
                _json({"ok": ok}, version1=args.output_version == 1)
            elif ok:
                print(format_user_success("Done. All waited downloads completed."))
            else:
                print(format_user_error(
                    "Wait finished, but not every download completed.",
                    "At least one waited job is missing, paused, cancelled, or failed.",
                    "Run `opendl ls` to see each job's status, then `opendl resume <id>` or `opendl wait <id>` to retry.",
                ), file=sys.stderr)
            return 0 if ok else 1

        if cmd == "rm":
            results = {i: mgr.remove(i, purge=args.purge) for i in args.ids}
            if args.json or args.output_version == 1:
                _json(results, version1=args.output_version == 1)
            else:
                for i, ok in results.items():
                    print(f"rm {i}: {'ok' if ok else 'not found'}")
            return 0

        if cmd == "limit":
            try:
                bps = parse_bytes(args.bytes_per_sec)
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                return 2
            ok = mgr.set_limit(args.id, bps)
            if args.json or args.output_version == 1:
                _json({"ok": ok, "id": args.id, "speed_limit": bps}, version1=args.output_version == 1)
            else:
                print("ok" if ok else "not found")
            return 0 if ok else 1

        if cmd == "refresh":
            try:
                ok = mgr.refresh(args.id, args.url)
            except ValueError as e:
                print(f"error: {e}", file=sys.stderr)
                return 2
            if args.json or args.output_version == 1:
                _json({"ok": ok, "id": args.id}, version1=args.output_version == 1)
            else:
                print("ok" if ok else "not found")
            return 0 if ok else 1

        if cmd == "fetch":
            batch_urls = []
            if getattr(args, "batch", None):
                try:
                    batch_urls = _read_batch(args.batch)
                except OSError as e:
                    print(f"error reading batch file {args.batch!r}: {e}", file=sys.stderr)
                    return 2
            ordered = []
            seen_u = set()
            for u in list(args.urls) + batch_urls:
                if u not in seen_u:
                    seen_u.add(u)
                    ordered.append(u)
            if not ordered:
                print("no URLs provided", file=sys.stderr)
                return 2
            results = []
            checksum, checksum_type, retries = _download_opts(args)
            meta = _collect_meta(args)
            show_prog = sys.stderr.isatty() and not (args.json or args.output_version == 1)
            raw_lim = getattr(args, "max_download_limit", None)
            explicit_job_limit = parse_bytes(raw_lim) if raw_lim is not None else 0
            explicit_dest_dir = _explicit_dir(args)
            for u in ordered:
                stop_ev = threading.Event()
                prog_t = None
                if show_prog:
                    prog_t = threading.Thread(target=_tty_progress, args=(stop_ev, mgr, u), daemon=True)
                    prog_t.start()
                try:
                    dest = mgr.fetch(
                        u,
                        dest_dir=explicit_dest_dir,
                        checksum=checksum,
                        checksum_type=checksum_type,
                        retries=retries,
                        connections=mgr.default_connections,
                        speed_limit=explicit_job_limit,
                        backend=mgr.backend,
                        category=args.category,
                        meta=meta or None,
                        on_duplicate=getattr(args, "on_duplicate", None) or "policy",
                    )
                    results.append({"url": u, "ok": True, "dest": dest})
                    if not (args.json or args.output_version == 1):
                        stop_ev.set()
                        if prog_t:
                            prog_t.join(timeout=1)
                        print(format_user_success("Done.", detail=f"File: {dest}"))
                except Exception as e:  # noqa
                    stop_ev.set()
                    if prog_t:
                        prog_t.join(timeout=1)
                    results.append({"url": u, "ok": False, "error": str(e)})
                    print(format_user_error(
                        f"Download failed for {redact_url(u)}.",
                        str(e),
                        "Check the URL/network and retry, or run `opendl doctor` to verify your setup.",
                    ), file=sys.stderr)
                finally:
                    stop_ev.set()
                    if prog_t:
                        prog_t.join(timeout=1)
            if args.json or args.output_version == 1:
                _json(results, version1=args.output_version == 1)
            return 0 if all(r["ok"] for r in results) else 1

        if cmd == "web":
            from .web import daemon
            from .web.native_host import installed_native_host_browsers
            if not installed_native_host_browsers(state_dir=_token_lookup_dir(args)):
                print("Tip: browser extension auto-wake is not configured yet. Run `opendl setup` to enable it.")
            try:
                daemon.validate_bind_policy(
                    args.host, certfile=args.cert, keyfile=args.key, allow_remote=bool(args.allow_remote)
                )
            except ValueError as exc:
                print(format_user_error(
                    "Refusing to start OpenDL daemon with the requested bind settings.",
                    str(exc),
                    "Use default loopback (`127.0.0.1`), or pass `--cert`, `--key`, and `--allow-remote` for remote access.",
                ), file=sys.stderr)
                return 2
            want_port = 1700 if args.port is None else args.port
            open_browser = (
                not getattr(args, "no_open", False)
                and os.environ.get("OPENDL_NO_BROWSER", "").strip().lower() not in ("1", "true", "yes", "on")
            )
            live = daemon.discover_running_daemon(mgr.db_path)
            if live and int(live.get("port") or 0) == int(want_port):
                live_url = str(live.get("url") or "").rstrip("/") + "/"
                print(f"OpenDL is already running at {live_url} (PID {live.get('pid')}).")
                print(f"Dashboard: {live_url}")
                if open_browser:
                    import webbrowser
                    opened = False
                    try:
                        opened = bool(webbrowser.open(live_url))
                    except Exception:
                        opened = False
                    if opened:
                        print("Opened the running dashboard in your browser. If prompted for a token, run `opendl token`.")
                    else:
                        print(f"Open {live_url} in your browser. If prompted for a token, run `opendl token`.")
                else:
                    print("Use `opendl server status` to inspect it, or `opendl web --port <PORT>` for another instance.")
                return 0
            active = mgr.start(allow_passive=True)
            if not active:
                print(
                    f"Note: another dispatcher holds {mgr.db_path}; web UI running in passive standby mode.",
                    file=sys.stderr,
                )
            try:
                daemon.serve(
                    mgr,
                    host=args.host,
                    port=want_port,
                    token=args.token or os.environ.get("OPENDL_TOKEN") or None,
                    certfile=args.cert,
                    keyfile=args.key,
                    allow_remote=bool(args.allow_remote),
                    allow_exec_hooks=bool(args.allow_exec_hooks),
                    open_browser=open_browser,
                )
            except daemon.DaemonBindError as exc:
                print(f"ERROR: {exc}", file=sys.stderr)
                return 1
            return 0

        if cmd == "server":
            from .web import daemon
            if args.action == "start":
                try:
                    daemon.validate_bind_policy(
                        args.host, certfile=args.cert, keyfile=args.key, allow_remote=bool(args.allow_remote)
                    )
                except ValueError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    return 2
                active = mgr.start(allow_passive=True)
                if not active:
                    print(
                        f"Note: another dispatcher holds {mgr.db_path}; server running in passive standby mode.",
                        file=sys.stderr,
                    )
                for u in args.urls:
                    mgr.add(u, on_duplicate="policy")
                try:
                    daemon.serve(
                        mgr,
                        host=args.host,
                        port=1700 if args.port is None else args.port,
                        token=args.token or os.environ.get("OPENDL_TOKEN") or None,
                        certfile=args.cert,
                        keyfile=args.key,
                        allow_remote=bool(args.allow_remote),
                        allow_exec_hooks=bool(args.allow_exec_hooks),
                        open_browser=False,
                    )
                except daemon.DaemonBindError as exc:
                    print(f"ERROR: {exc}", file=sys.stderr)
                    return 1
            elif args.action == "status":
                from .web.remote import RemoteMgr
                live = daemon.discover_running_daemon(mgr.db_path)
                if live:
                    try:
                        st = RemoteMgr(live["url"], token=live.get("token")).stats()
                    except Exception:
                        st = mgr.stats()
                    print(json.dumps({"running": True, "pid": live.get("pid"), "port": live.get("port"), "url": live.get("url"), "db": mgr.db_path, **st}, indent=2))
                else:
                    print(json.dumps({"running": False, "db": mgr.db_path, **mgr.stats()}, indent=2))
            return 0

        if cmd == "queue":
            if args.qaction == "add":
                try:
                    q_limit = parse_bytes(args.speed_limit)
                except ValueError as e:
                    print(f"error: {e}", file=sys.stderr)
                    return 2
                q = mgr.add_queue(Queue(name=args.name, concurrency=args.concurrency, speed_limit=q_limit))
                if args.json or args.output_version == 1:
                    _json({"ok": True, "queue": q.__dict__}, version1=args.output_version == 1)
                else:
                    print(f"queue {args.name} added")
            else:
                queues = [q.__dict__ for q in mgr.list_queues()]
                if args.json or args.output_version == 1:
                    _json(queues, version1=args.output_version == 1)
                else:
                    for q in mgr.list_queues():
                        print(f"{q.name}\tconcurrency={q.concurrency}\tspeed_limit={q.speed_limit}")
            return 0

        if cmd == "schedule":
            if args.saction == "add":
                days = []
                if args.days:
                    try:
                        days = [int(x.strip()) for x in args.days.split(",") if x.strip()]
                        if any(d < 0 or d > 6 for d in days):
                            raise ValueError("days must be 0..6 (Mon..Sun)")
                    except ValueError as e:
                        print(f"invalid --days: {e}", file=sys.stderr)
                        return 2
                s = Schedule(
                    target=args.target, kind=args.kind, at=args.at,
                    interval_seconds=args.interval, days=days,
                    start=args.start, stop=args.stop, tz=args.tz,
                    queue=args.queue, url=args.url,
                )
                mgr.add_schedule(s)
                print(f"schedule {s.id} added")
                return 0
            if args.saction == "ls":
                for s in mgr.list_schedules():
                    print(json.dumps(s.to_dict(), ensure_ascii=False))
                return 0
            if args.saction == "rm":
                mgr.remove_schedule(args.id)
                print("removed")
                return 0
            for s in mgr.list_schedules():
                print(json.dumps(s.to_dict(), ensure_ascii=False))
            return 0

        if cmd == "log":
            events = mgr.store.list_events(max(1, args.n))
            if args.json:
                _json(events)
            else:
                for e in events:
                    ts = e.get("time")
                    ts_str = (
                        datetime.datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
                        if isinstance(ts, (int, float)) else str(ts or "")
                    )
                    detail = ""
                    try:
                        d = json.loads(e.get("data") or "{}")
                        if isinstance(d, dict) and d.get("error"):
                            detail = f"  err={str(d['error'])[:50]}"
                    except Exception:
                        pass
                    print(f"{ts_str:<20} {e.get('type',''):<18} job={e.get('job_id') or '-':<16} queue={e.get('queue') or '-'}{detail}")
            return 0

        if cmd == "metrics":
            print(render_job_metrics(mgr.stats()), end="")
            return 0

        if cmd == "snail":
            if getattr(args, "speed", None) is not None:
                mgr.update_config(snail_speed_limit=parse_bytes(args.speed))
            st = args.state
            snail_enabled: Optional[bool] = None if st == "toggle" else (st == "on")
            _json(mgr.toggle_snail_mode(snail_enabled))
            return 0

        if cmd == "mode":
            _json(mgr.set_traffic_mode(args.profile))
            return 0

        if cmd == "config":
            _json({
                "download_dir": mgr.download_dir, "db": mgr.db_path, "max_concurrent": mgr.max_concurrent,
                "default_connections": mgr.default_connections, "backend": mgr.backend, "speed_limit": mgr.speed_limit,
                "auto_categorize": mgr.auto_categorize, "proxy_mode": getattr(mgr, "proxy_mode", "system"),
                "proxy_url": redact_url(getattr(mgr, "proxy_url", "") or ""),
                "duplicate_policy": getattr(mgr, "duplicate_policy", "smart"),
                "max_connections_per_host": getattr(mgr, "max_connections_per_host", 8),
                "max_total_connections": getattr(mgr, "max_total_connections", 32),
                "traffic_mode": getattr(mgr, "traffic_mode", "high"),
                "snail_mode": getattr(mgr, "traffic_mode", "high") == "snail",
                "prevent_sleep": getattr(mgr, "prevent_sleep", "off"),
                "aria2c_available": aria2c_available(),
                "ytdlp_available": ytdlp_available(), "version": __version__, "output_schema": OUTPUT_SCHEMA_VERSION,
            })
            return 0

        if cmd == "status":
            _json(mgr.stats())
            return 0

        if cmd == "tui":
            from .tui import run_tui
            from .web.daemon import discover_running_daemon
            from .web.remote import RemoteMgr
            live = discover_running_daemon(mgr.db_path)
            if live:
                run_tui(RemoteMgr(live["url"], token=live.get("token")), interval=args.interval)
                return 0
            mgr.start(allow_passive=True)
            try:
                run_tui(mgr, interval=args.interval)
            finally:
                mgr.stop()
            return 0

        build_parser().print_help()
        return 0
    finally:
        mgr.store.close()


if __name__ == "__main__":
    raise SystemExit(main())
