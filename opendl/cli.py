"""OpenDL command-line interface."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from . import __version__
from .core import DownloadManager, aria2c_available, ytdlp_available
from .model import Queue, Schedule

OUTPUT_SCHEMA_VERSION = 1
BACKENDS = ["auto", "http", "native", "aria2", "ytdlp", "yt-dlp"]


def _mgr(args) -> DownloadManager:
    return DownloadManager(
        download_dir=args.output or args.download_dir or ".",
        db_path=args.db or None,
        max_concurrent=args.max_concurrent,
        default_connections=args.connections,
        backend=args.backend,
        speed_limit=args.max_download_limit,
        auto_categorize=not args.no_categorize,
    )


def _read_batch(path: str) -> list:
    urls = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                urls.append(line)
    return urls


def _json(obj, version1=False):
    out = {"ok": True, "schema": "opendl.v1", "version": OUTPUT_SCHEMA_VERSION, "data": obj} if version1 else obj
    print(json.dumps(out, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="opendl", description="OpenDL unified terminal download manager")
    p.add_argument("--version", action="store_true", help="print version and exit")
    p.add_argument("--output", "-o", default=None, help="download directory")
    p.add_argument("--download-dir", default=None)
    p.add_argument("--db", default=None, help="SQLite db path (default: <output>/opendl.db)")
    p.add_argument("--max-concurrent", type=int, default=4)
    p.add_argument("--connections", type=int, default=4, help="max connections per server")
    p.add_argument("--max-download-limit", type=int, default=0, help="global speed limit bytes/sec")
    p.add_argument("--backend", default="auto", choices=BACKENDS)
    p.add_argument("--no-categorize", action="store_true", help="disable auto file categorization")
    sub = p.add_subparsers(dest="command")

    def common(sp):
        sp.add_argument("--output-version", type=int, default=0)
        sp.add_argument("--json", action="store_true")

    a = sub.add_parser("add", aliases=["get"], help="add URL(s) to the queue")
    a.add_argument("urls", nargs="*")
    a.add_argument("--batch", "-b")
    a.add_argument("--confirm", action="store_true")
    a.add_argument("--queue", default="default")
    a.add_argument("--priority", type=int, default=0)
    a.add_argument("--checksum")
    a.add_argument("--checksum-type", default="sha256", choices=["sha256", "sha1", "md5", "sha512"])
    a.add_argument("--retries", type=int, default=3)
    a.add_argument("--category", default=None)
    common(a)

    ls = sub.add_parser("ls", help="list downloads")
    ls.add_argument("--status", default=None)
    ls.add_argument("--queue", default=None)
    common(ls)

    for name in ("pause", "resume", "cancel"):
        sp = sub.add_parser(name); sp.add_argument("ids", nargs="*"); common(sp)
    w = sub.add_parser("wait"); w.add_argument("ids", nargs="*"); common(w)

    rm = sub.add_parser("rm"); rm.add_argument("ids", nargs="+"); rm.add_argument("--purge", action="store_true"); common(rm)

    lim = sub.add_parser("limit"); lim.add_argument("id"); lim.add_argument("bytes_per_sec", type=int); common(lim)
    rf = sub.add_parser("refresh"); rf.add_argument("id"); rf.add_argument("url", nargs="?", default=None); common(rf)

    f = sub.add_parser("fetch", help="download now without persistent queue")
    f.add_argument("urls", nargs="+")
    f.add_argument("--checksum"); f.add_argument("--checksum-type", default="sha256")
    common(f)

    srv = sub.add_parser("server", help="run headless daemon")
    web = sub.add_parser("web", help="run daemon + web dashboard"); web.add_argument("--port", type=int, default=1700); web.add_argument("--host", default="127.0.0.1"); web.add_argument("--token", default=None)
    srv.add_argument("action", nargs="?", default="start", choices=["start", "status", "stop"])
    srv.add_argument("--port", type=int, default=1700)
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--token", default=None)
    srv.add_argument("urls", nargs="*")

    q = sub.add_parser("queue"); qsub = q.add_subparsers(dest="qaction")
    qa = qsub.add_parser("add"); qa.add_argument("name"); qa.add_argument("--concurrency", type=int, default=4); qa.add_argument("--speed-limit", type=int, default=0)
    qsub.add_parser("ls")

    sch = sub.add_parser("schedule"); ssub = sch.add_subparsers(dest="saction")
    sa = ssub.add_parser("add")
    sa.add_argument("--kind", default="at", choices=["at", "daily", "weekly", "interval"])
    sa.add_argument("--at", default=None); sa.add_argument("--interval", type=int, default=0)
    sa.add_argument("--target", default="default"); sa.add_argument("--url", default=None)
    sa.add_argument("--queue", default="default"); sa.add_argument("--start", default=None); sa.add_argument("--stop", default=None); sa.add_argument("--days", default=None)
    ssub.add_parser("ls"); sd = ssub.add_parser("rm"); sd.add_argument("id")

    mcp = sub.add_parser("mcp", help="run OpenDL MCP server (stdio or --http)"); mcp.add_argument("rest", nargs=argparse.REMAINDER)
    svc = sub.add_parser("service", help="print user-service snippets (not auto-installed)"); svc.add_argument("--name", default="opendl"); svc.add_argument("--root", default="Downloads"); svc.add_argument("--port", type=int, default=8000); svc.add_argument("--install", action="store_true", help="write systemd user unit (not auto-start)"); svc.add_argument("--dest-dir", default=None); svc.add_argument("--token", default="CHANGE_ME")
    conn = sub.add_parser("connect", help="connect to a remote OpenDL daemon/MCP (token + http; tunnel SSH)"); conn.add_argument("host"); conn.add_argument("--token", default=None); conn.add_argument("--local-port", type=int, default=None); conn.add_argument("--ssh-user", default=None); conn.add_argument("--ssh-port", type=int, default=22)
    sub.add_parser("metrics", help="render Prometheus-style metrics")
    logp = sub.add_parser("log", help="recent events"); logp.add_argument("-n", type=int, default=20); logp.add_argument("--json", action="store_true")
    sub.add_parser("config"); sub.add_parser("token"); sub.add_parser("status"); sub.add_parser("version")
    tui = sub.add_parser("tui"); tui.add_argument("--interval", type=float, default=1.0); tui.add_argument("--host", default=None, help="connect TUI to a running `opendl web`/`opendl server` daemon (same live backend)"); tui.add_argument("--token", default=None)
    return p


def main(argv: Optional[list] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.version or args.command == "version":
        print(f"opendl {__version__}"); return 0
    if args.command is None:
        # bare `opendl` opens the attractive TUI (like Surge); `opendl --help` still prints help
        from .tui import run_tui
        mgr = _mgr(args); mgr.start()
        try:
            run_tui(mgr)
        finally:
            mgr.stop(); mgr.store.close()
        return 0

    if args.command == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main(args.rest)
    mgr = _mgr(args)
    cmd = args.command
    try:
        if cmd in ("add", "get"):
            urls = list(args.urls) + (_read_batch(args.batch) if args.batch else [])
            seen, ordered = set(), []
            for u in urls:
                if u not in seen:
                    seen.add(u); ordered.append(u)
            if not ordered:
                print("no URLs provided", file=sys.stderr); return 2
            if args.confirm and args.batch and not args.json:
                print("About to queue:", file=sys.stderr)
                for u in ordered:
                    print("  " + u, file=sys.stderr)
            items = []
            for i, u in enumerate(ordered, 1):
                job = mgr.add(u, queue=args.queue, priority=args.priority, checksum=args.checksum,
                              checksum_type=args.checksum_type, retries=args.retries, category=args.category,
                              dest_dir=args.output, connections=args.connections,
                              speed_limit=args.max_download_limit, backend=args.backend)
                items.append({"input_index": i, "status": "queued", "id": job.id, "filename": job.filename})
                if not (args.json or args.output_version == 1):
                    print(f'Input {i}: queued "{job.id}" {job.filename}')
            if args.json or args.output_version == 1:
                _json(items, version1=args.output_version == 1)
            return 0

        if cmd == "ls":
            jobs = [j.to_dict() for j in mgr.list(status=args.status, queue=args.queue)]
            if args.json or args.output_version == 1:
                _json(jobs, version1=args.output_version == 1); return 0
            print(f"{'ID':<18}{'FILENAME':<28}{'STATUS':<11}{'PROG':>7} {'SPEED':>12} {'SIZE':>12}")
            for j in jobs:
                fn = (j["filename"] or "")[:26]
                speed = f"{j['speed']/1e6:.2f}M" if j["speed"] else "-"
                print(f"{j['id']:<18}{fn:<28}{j['status']:<11}{j['progress']:>6}% {speed:>12} {j['total'] if j['total'] else '-':>12}")
            return 0

        if cmd in ("pause", "resume", "cancel"):
            fn = {"pause": mgr.pause, "resume": mgr.resume, "cancel": mgr.cancel}[cmd]
            ids = args.ids or [j.id for j in mgr.list()]
            results = {i: fn(i) for i in ids}
            if args.json or args.output_version == 1:
                _json(results, version1=args.output_version == 1)
            else:
                for i, ok in results.items():
                    print(f"{cmd} {i}: {'ok' if ok else 'not found'}")
            return 0

        if cmd == "wait":
            mgr.start(); ok = mgr.wait(args.ids or None); mgr.stop()
            if args.json or args.output_version == 1:
                _json({"ok": ok}, version1=args.output_version == 1)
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
            ok = mgr.set_limit(args.id, args.bytes_per_sec); print("ok" if ok else "not found"); return 0 if ok else 1
        if cmd == "refresh":
            ok = mgr.refresh(args.id, args.url); print("ok" if ok else "not found"); return 0 if ok else 1

        if cmd == "fetch":
            results = []
            for u in args.urls:
                try:
                    dest = mgr.fetch(u, checksum=args.checksum, checksum_type=args.checksum_type)
                    results.append({"url": u, "ok": True, "dest": dest})
                    if not (args.json or args.output_version == 1):
                        print(dest)
                except Exception as e:  # noqa
                    results.append({"url": u, "ok": False, "error": str(e)}); print(f"error: {e}", file=sys.stderr)
            if args.json or args.output_version == 1:
                _json(results, version1=args.output_version == 1)
            return 0 if all(r["ok"] for r in results) else 1

        if cmd == "web":
            from . import daemon
            mgr.start(); daemon.serve(mgr, host=args.host, port=args.port, token=args.token); return 0

        if cmd == "server":
            from . import daemon
            if args.action == "start":
                mgr.start()
                for u in args.urls:
                    mgr.add(u)
                daemon.serve(mgr, host=args.host, port=args.port, token=args.token)
            elif args.action == "status":
                print(json.dumps(mgr.stats(), indent=2))
            elif args.action == "stop":
                print("stop a running server with Ctrl-C/SIGTERM or POST /api/stop", file=sys.stderr)
            return 0

        if cmd == "queue":
            if args.qaction == "add":
                mgr.add_queue(Queue(name=args.name, concurrency=args.concurrency, speed_limit=args.speed_limit))
                print(f"queue {args.name} added")
            else:
                for q in mgr.list_queues():
                    print(f"{q.name}\tconcurrency={q.concurrency}\tspeed_limit={q.speed_limit}")
            return 0

        if cmd == "schedule":
            if args.saction == "add":
                days = [int(x) for x in args.days.split(",")] if args.days else []
                s = Schedule(target=args.target, kind=args.kind, at=args.at, interval_seconds=args.interval,
                             days=days, start=args.start, stop=args.stop, queue=args.queue, url=args.url)
                mgr.add_schedule(s); print(f"schedule {s.id} added"); return 0
            if args.saction == "ls":
                for s in mgr.list_schedules():
                    print(json.dumps(s.to_dict(), ensure_ascii=False))
                return 0
            if args.saction == "rm":
                mgr.remove_schedule(args.id); print("removed"); return 0
            return 0

        if cmd == "service":
            from .extras import service_plan
            _json(service_plan(name=args.name, root=args.root, port=args.port)); return 0

        if cmd == "connect":
            from .extras import connect_info
            _json(connect_info(args.host, args.token)); return 0

        if cmd == "log":
            events = mgr.store.list_events(max(1, args.n))
            if args.json:
                _json(events)
            else:
                for e in events:
                    print(f"{e.get('time',''):<12} {e.get('type',''):<18} job={e.get('job_id') or '-':<16} queue={e.get('queue') or '-'}")
            return 0

        if cmd == "metrics":
            s = mgr.stats()
            print(f"opendl_total {s['total']}\nopendl_active {s['active']}\nopendl_queued {s['queued']}\n"
                  f"opendl_completed {s['completed']}\nopendl_failed {s['failed']}\nopendl_canceled {s['canceled']}\n"
                  f"opendl_downloading_bytes_per_second {s['downloading_bytes_per_sec']}"); return 0

        if cmd == "config":
            _json({"download_dir": mgr.download_dir, "db": mgr.db_path, "max_concurrent": mgr.max_concurrent,
                   "default_connections": mgr.default_connections, "backend": mgr.backend, "speed_limit": mgr.speed_limit,
                   "auto_categorize": mgr.auto_categorize, "aria2c_available": aria2c_available(),
                   "ytdlp_available": ytdlp_available(), "version": __version__, "output_schema": OUTPUT_SCHEMA_VERSION})
            return 0

        if cmd == "token":
            import secrets; print(secrets.token_hex(18)); return 0
        if cmd == "status":
            _json(mgr.stats()); return 0
        if cmd == "tui":
            from .tui import run_tui
            mgr.start()
            try:
                run_tui(mgr, interval=args.interval)
            finally:
                mgr.stop()
            return 0

        build_parser().print_help(); return 0
    finally:
        mgr.store.close()


if __name__ == "__main__":
    raise SystemExit(main())



