"""OpenDL MCP server (FastMCP). Download manager for humans AND AI agents.

stdio (default) or streamable-http. Reuses DownloadManager. Safe for untrusted agents.
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from typing import Optional

from .. import __version__
from ..core import DownloadManager, aria2c_available, default_db_path, default_download_dir, ytdlp_available
from ..core.errors import DownloadError, file_checksum
from ..core.fsutil import secure_file_permissions
from .safety import (
    UnsafePath,
    UnsafeUrl,
    assert_inside_root,
    is_inside_root,
    validate_url,
)
from ..core.model import Queue, Schedule, Status

try:
    from fastmcp import FastMCP
    from fastmcp.server.auth import AccessToken, TokenVerifier
    _HAS_MCP = True
except Exception:  # noqa
    _HAS_MCP = False
    FastMCP = None
    AccessToken = None
    TokenVerifier = object  # type: ignore


def mcp_available() -> bool:
    return _HAS_MCP


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _make_verifier(token: Optional[str]):
    if not token or not _HAS_MCP:
        return None

    class _StaticTokenVerifier(TokenVerifier):  # type: ignore
        def __init__(self, expected: str):
            super().__init__()
            self.expected = expected

        async def verify_token(self, tok: str):
            if secrets.compare_digest(tok, self.expected):
                return AccessToken(token=tok, client_id="opendl-agent", scopes=[])  # type: ignore
            return None

    return _StaticTokenVerifier(token)


def _ensure_mcp_http_token(root_dir: str, token: Optional[str]) -> str:
    if token:
        return token
    path = os.path.join(root_dir, "opendl-mcp.token")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                existing = f.read().strip()
            if existing:
                return existing
        except OSError:
            pass
    tok = secrets.token_hex(18)
    with open(path, "w", encoding="utf-8") as f:
        f.write(tok)
    secure_file_permissions(path)
    return tok


def build_mcp(mgr: DownloadManager, token: Optional[str] = None, allowed_roots: Optional[list] = None,
              allow_private: bool = False, allow_torrent: bool = False):
    if not _HAS_MCP:
        raise RuntimeError("fastmcp not installed; pip install 'opendl[mcp]' or pip install fastmcp")

    try:
        mcp = FastMCP("opendl", version=__version__, auth=_make_verifier(token))  # type: ignore
    except TypeError:
        mcp = FastMCP("opendl", auth=_make_verifier(token))  # type: ignore

    root = os.path.abspath(mgr.download_dir)
    roots = [os.path.abspath(r) for r in (allowed_roots or [root])]
    allowed_schemes = ("http", "https")
    if allow_torrent:
        allowed_schemes = ("http", "https", "magnet")

    def check_url(url: str) -> str:
        return validate_url(url, allowed_schemes=allowed_schemes, allow_private=allow_private, allow_torrent=allow_torrent)

    def _redirect_guard(u: str) -> bool:
        try:
            validate_url(u, allowed_schemes=allowed_schemes, allow_private=allow_private, allow_torrent=allow_torrent)
            return True
        except Exception:
            return False

    mgr.redirect_guard = _redirect_guard  # re-validate redirects (SSRF-via-redirect)

    def _confined_output(output: Optional[str]) -> Optional[str]:
        if not output:
            return None
        candidate = output if os.path.isabs(output) else os.path.join(root, output)
        cand_abs = os.path.abspath(candidate)
        for r in roots:
            if is_inside_root(r, cand_abs):
                os.makedirs(cand_abs, exist_ok=True)
                return cand_abs
        raise UnsafePath(f"output outside allowed roots: {output}")

    def _safe_config() -> dict:
        return {
            "ok": True,
            "version": __version__,
            "download_dir": mgr.download_dir,
            "db": mgr.db_path,
            "max_concurrent": mgr.max_concurrent,
            "default_connections": mgr.default_connections,
            "backend": mgr.backend,
            "speed_limit": mgr.speed_limit,
            "auto_categorize": mgr.auto_categorize,
            "proxy_mode": getattr(mgr, "proxy_mode", "system"),
            "duplicate_policy": getattr(mgr, "duplicate_policy", "smart"),
            "allowed_roots": roots,
            "allow_private": allow_private,
            "allow_torrent": allow_torrent,
            "aria2c_available": aria2c_available(),
            "ytdlp_available": ytdlp_available(),
            "schema": "opendl.mcp.v1",
        }

    # ---------------- tools ----------------
    @mcp.tool
    def opendl_add(
        url: str,
        output: Optional[str] = None,
        filename: Optional[str] = None,
        queue: str = "default",
        priority: int = 0,
        connections: int = 4,
        speed_limit: int = 0,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        backend: str = "auto",
        retries: int = 3,
        schedule_id: Optional[str] = None,
        on_duplicate: Optional[str] = None,
    ) -> dict:
        """Add a download to the queue. URL scheme allowlisted; SSRF-safe; output confined to allowed roots. Returns safe receipt."""
        try:
            u = check_url(url)
            out_dir = _confined_output(output)
            job = mgr.add(
                u, filename=filename, dest_dir=out_dir, queue=queue, priority=priority,
                connections=max(1, int(connections)), speed_limit=max(0, int(speed_limit)),
                checksum=checksum, checksum_type=checksum_type, backend=backend,
                retries=max(0, int(retries)), schedule_id=schedule_id,
                meta={
                    "origin": "mcp",
                    "actor": "opendl-mcp",
                    "mcp_allow_private": bool(allow_private),
                    "mcp_allow_torrent": bool(allow_torrent),
                },
                on_duplicate=on_duplicate or "policy",
            )
            return {
                "ok": True,
                "id": job.id,
                "status": job.status.value,
                "filename": job.filename,
                "queue": job.queue,
                "total": job.total,
                "protocol": job.protocol,
                "duplicate": bool(getattr(job, "_duplicate", False)),
                "action": getattr(job, "_duplicate_action", "queued"),
            }
        except (UnsafeUrl, UnsafePath, ValueError, DownloadError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    async def opendl_fetch(
        url: str,
        output: Optional[str] = None,
        connections: int = 4,
        speed_limit: int = 0,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        backend: str = "auto",
        retries: int = 3,
        on_duplicate: Optional[str] = None,
    ) -> dict:
        """One-shot download; the job record is kept for status/history (no schedule is created). Returns dest + sha256 + size + verified. Safe."""
        try:
            u = check_url(url)
            out_dir = _confined_output(output)
            dest = await asyncio.to_thread(
                mgr.fetch, u, dest_dir=out_dir, connections=max(1, int(connections)),
                speed_limit=max(0, int(speed_limit)), checksum=checksum,
                checksum_type=checksum_type, backend=backend, retries=max(0, int(retries)),
                meta={
                    "origin": "mcp",
                    "actor": "opendl-mcp",
                    "mcp_allow_private": bool(allow_private),
                    "mcp_allow_torrent": bool(allow_torrent),
                },
                on_duplicate=on_duplicate or "policy",
            )
            size = os.path.getsize(dest)
            sha = file_checksum(dest, "sha256")
            verified = None
            if checksum:
                verified = file_checksum(dest, checksum_type).lower() == checksum.lower()
            actual_backend = backend
            if backend == "auto":
                for j in reversed(mgr.list()):
                    if j.dest and os.path.abspath(j.dest) == os.path.abspath(dest):
                        actual_backend = mgr._pick_engine(j).name
                        break
            return {"ok": True, "dest": dest, "filename": os.path.basename(dest), "size": size,
                    "sha256": sha, "checksum_type": checksum_type if checksum else None,
                    "checksum_verified": verified, "backend": actual_backend}
        except (UnsafeUrl, UnsafePath, ValueError, DownloadError) as e:
            return {"ok": False, "error": str(e)}
        except Exception as e:  # noqa
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_ls(status: Optional[str] = None, queue: Optional[str] = None) -> dict:
        """List downloads. `status` in queued/active/paused/completed/failed/canceled."""
        jobs = [j.to_dict() for j in mgr.list(status=status, queue=queue)]
        return {"ok": True, "count": len(jobs), "jobs": jobs}

    @mcp.tool
    def opendl_status(id: str) -> dict:
        """Status of one job by id."""
        j = mgr.get(id)
        return {"ok": bool(j), "job": j.to_dict() if j else None}

    @mcp.tool
    def opendl_pause(id: str) -> dict:
        """Pause a download."""
        return {"ok": mgr.pause(id)}

    @mcp.tool
    def opendl_resume(id: str) -> dict:
        """Resume a paused/failed/canceled download."""
        return {"ok": mgr.resume(id)}

    @mcp.tool
    def opendl_cancel(id: str) -> dict:
        """Cancel a download (keeps resumable data + record)."""
        return {"ok": mgr.cancel(id)}

    @mcp.tool
    def opendl_refresh(id: str, url: Optional[str] = None) -> dict:
        """Retry / change URL of a paused or errored download."""
        if url:
            try:
                url = check_url(url)
            except UnsafeUrl as e:
                return {"ok": False, "error": str(e)}
        return {"ok": mgr.refresh(id, url)}

    @mcp.tool
    def opendl_rm(id: str, purge: bool = False) -> dict:
        """Remove a download record. `purge=true` also deletes the downloaded file inside allowed roots."""
        job = mgr.get(id)
        if not job:
            return {"ok": False, "error": "not found"}
        if purge and job.dest:
            try:
                target = os.path.realpath(os.path.abspath(job.dest))
            except OSError:
                target = os.path.abspath(job.dest)
            if not any(is_inside_root(r, target) for r in roots):
                return {"ok": False, "error": "refusing to purge a file outside allowed roots"}
        return {"ok": mgr.remove(id, purge=bool(purge))}

    @mcp.tool
    def opendl_limit(id: str, bytes_per_sec: int) -> dict:
        """Set per-download speed limit in bytes/sec (0=unlimited)."""
        return {"ok": mgr.set_limit(id, max(0, int(bytes_per_sec)))}

    @mcp.tool
    async def opendl_wait(ids: Optional[list] = None, timeout_seconds: float = 60.0) -> dict:
        """Wait for given jobs (or all) to finish. Returns whether all completed."""
        ok = await asyncio.to_thread(mgr.wait, ids or None, timeout_seconds)
        return {"ok": ok}

    @mcp.tool
    def opendl_queue_add(name: str, concurrency: int = 4, speed_limit: int = 0) -> dict:
        """Create/update a named queue."""
        try:
            if not name or not name.strip():
                return {"ok": False, "error": "queue name required"}
            mgr.add_queue(Queue(name=name.strip(), concurrency=max(1, int(concurrency)), speed_limit=max(0, int(speed_limit))))
            return {"ok": True, "queue": name.strip()}
        except (ValueError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_queue_ls() -> dict:
        """List queues."""
        return {"ok": True, "queues": [q.__dict__ for q in mgr.list_queues()]}

    @mcp.tool
    def opendl_queue_rm(name: str) -> dict:
        """Remove a named queue (cannot remove 'default')."""
        return {"ok": mgr.remove_queue(str(name))}

    @mcp.tool
    def opendl_pause_all(queue: Optional[str] = None) -> dict:
        """Pause all active/queued downloads (optionally scoped to a queue)."""
        jobs = mgr.list(queue=queue) if queue else mgr.list()
        n = sum(1 for j in jobs if j.status in (Status.ACTIVE, Status.QUEUED) and mgr.pause(j.id))
        return {"ok": True, "count": n}

    @mcp.tool
    def opendl_resume_all(queue: Optional[str] = None) -> dict:
        """Resume all paused/failed/canceled downloads (optionally scoped to a queue)."""
        jobs = mgr.list(queue=queue) if queue else mgr.list()
        n = sum(1 for j in jobs if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED) and mgr.resume(j.id))
        return {"ok": True, "count": n}

    @mcp.tool
    def opendl_cancel_all(queue: Optional[str] = None) -> dict:
        """Cancel all active/queued/paused downloads (optionally scoped to a queue)."""
        jobs = mgr.list(queue=queue) if queue else mgr.list()
        n = sum(1 for j in jobs if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED) and mgr.cancel(j.id))
        return {"ok": True, "count": n}

    @mcp.tool
    def opendl_job_edit(
        id: str,
        url: Optional[str] = None,
        priority: Optional[int] = None,
        queue: Optional[str] = None,
        connections: Optional[int] = None,
        speed_limit: Optional[int] = None,
        backend: Optional[str] = None,
        category: Optional[str] = None,
    ) -> dict:
        """Edit fields of an existing download job (URL validated if provided)."""
        try:
            if url:
                url = check_url(url)
            ok = mgr.update_job(
                id, url=url, priority=priority, queue=queue,
                connections=connections, speed_limit=speed_limit,
                backend=backend, category=category,
            )
            return {"ok": ok}
        except (UnsafeUrl, ValueError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_purge_completed(remove_files: bool = False) -> dict:
        """Remove finished download records. Only deletes files inside allowed roots when remove_files=true."""
        def _path_ok(p: str) -> bool:
            try:
                target = os.path.realpath(os.path.abspath(p))
            except OSError:
                target = os.path.abspath(p)
            return any(is_inside_root(r, target) for r in roots)

        if remove_files:
            for st in (Status.COMPLETED.value, Status.CANCELED.value, Status.FAILED.value):
                for j in mgr.list(status=st):
                    if j.dest and not _path_ok(j.dest):
                        return {"ok": False, "error": "refusing to purge files outside allowed roots"}
        cnt = mgr.purge_completed(remove_files=bool(remove_files), path_guard=_path_ok if remove_files else None)
        return {"ok": True, "count": cnt}

    @mcp.tool
    def opendl_schedule_add(
        kind: str = "at", at: Optional[str] = None, interval_seconds: int = 0, target: str = "default",
        url: Optional[str] = None, queue: str = "default", start: Optional[str] = None, stop: Optional[str] = None,
        days: Optional[list] = None, tz: str = "UTC",
    ) -> dict:
        """Add schedule. kind: at|daily|weekly|interval. `url` (if any) is checked safe. `at`: ISO or HH:MM."""
        try:
            if kind not in ("at", "daily", "weekly", "interval"):
                return {"ok": False, "error": f"invalid schedule kind: {kind!r}"}
            u = check_url(url) if url else None
            s = Schedule(
                target=target, kind=kind, at=at, interval_seconds=max(0, int(interval_seconds)),
                days=days or [], start=start, stop=stop, tz=tz, queue=queue, url=u,
            )
            mgr.add_schedule(s)
            return {"ok": True, "id": s.id}
        except (UnsafeUrl, ValueError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_schedule_ls() -> dict:
        """List schedules."""
        return {"ok": True, "schedules": [s.to_dict() for s in mgr.list_schedules()]}

    @mcp.tool
    def opendl_schedule_toggle(id: str, enabled: Optional[bool] = None) -> dict:
        """Enable or disable a schedule."""
        en = mgr.toggle_schedule(id, enabled)
        return {"ok": en is not None, "enabled": en}

    @mcp.tool
    def opendl_schedule_rm(id: str) -> dict:
        """Remove a schedule."""
        mgr.remove_schedule(id)
        return {"ok": True}

    @mcp.tool
    def opendl_events(limit: int = 50) -> dict:
        """Recent events (queued/started/completed/failed/canceled/paused/resumed/...)."""
        return {"ok": True, "events": mgr.store.list_events(max(1, min(int(limit), 500)))}

    @mcp.tool
    def opendl_config() -> dict:
        """Effective config (no secrets)."""
        return _safe_config()

    @mcp.tool
    def opendl_checksum(path: str, checksum_type: str = "sha256") -> dict:
        """Compute checksum of a completed file inside allowed roots. No arbitrary local read."""
        try:
            cand = path if os.path.isabs(path) else os.path.join(root, path)
            cand_abs = os.path.abspath(cand)
            for r in roots:
                if is_inside_root(r, cand_abs):
                    target = assert_inside_root(r, cand_abs)
                    if not os.path.isfile(target):
                        return {"ok": False, "error": "not a file"}
                    return {"ok": True, "path": target, "checksum_type": checksum_type, "checksum": file_checksum(target, checksum_type)}
            return {"ok": False, "error": "path outside allowed roots"}
        except (UnsafePath, ValueError, OSError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_stats() -> dict:
        """Aggregate stats."""
        return {"ok": True, "stats": mgr.stats()}

    @mcp.tool
    def opendl_version() -> dict:
        """OpenDL + MCP schema version."""
        return {"ok": True, "opendl": __version__, "mcp_schema": "opendl.mcp.v1"}

    # ---------------- resources ----------------
    @mcp.resource("opendl://version")
    def res_version() -> str:
        return json.dumps({"opendl": __version__, "mcp_schema": "opendl.mcp.v1"})

    @mcp.resource("opendl://config")
    def res_config() -> str:
        return json.dumps(_safe_config(), ensure_ascii=False)

    @mcp.resource("opendl://jobs")
    def res_jobs() -> str:
        return json.dumps([j.to_dict() for j in mgr.list()], ensure_ascii=False)

    @mcp.resource("opendl://jobs/{id}")
    def res_job(id: str) -> str:
        j = mgr.get(id)
        return json.dumps(j.to_dict() if j else {"error": "not found"}, ensure_ascii=False)

    @mcp.resource("opendl://queues")
    def res_queues() -> str:
        return json.dumps([q.__dict__ for q in mgr.list_queues()])

    @mcp.resource("opendl://schedules")
    def res_schedules() -> str:
        return json.dumps([s.to_dict() for s in mgr.list_schedules()])

    @mcp.resource("opendl://events")
    def res_events() -> str:
        return json.dumps(mgr.store.list_events(100))

    @mcp.resource("opendl://jobs/{id}/file")
    def res_job_file(id: str) -> str:
        j = mgr.get(id)
        if not j or j.status != Status.COMPLETED or not j.dest or not os.path.isfile(j.dest):
            return json.dumps({"error": "no completed file"})
        dest_abs = os.path.abspath(j.dest)
        for r in roots:
            if is_inside_root(r, dest_abs):
                with open(dest_abs, "rb") as f:
                    data = f.read(2 * 1024 * 1024)  # resource payload cap
                return data.decode("utf-8", errors="replace")
        return json.dumps({"error": "file outside allowed roots"})

    # ---------------- prompts ----------------
    @mcp.prompt
    def download(url: str, output: Optional[str] = None) -> str:
        """Download a URL safely."""
        return f"Use opendl_fetch to download {url!r} safely" + (f" into {output!r}." if output else ".")

    @mcp.prompt
    def download_and_summarize(url: str) -> str:
        """Download then summarize."""
        return f"Use opendl_fetch on {url!r}, read opendl://jobs/{{id}}/file, then summarize the contents."

    @mcp.prompt
    def batch_download(urls: list) -> str:
        """Download many URLs."""
        return "Add each URL with opendl_add, then opendl_wait, then report opendl_ls. URLs:\n" + "\n".join(f"- {u}" for u in urls)

    @mcp.prompt
    def check_download(id: str) -> str:
        """Verify a completed download."""
        return f"Call opendl_status('{id}') and opendl_checksum on its dest; report size + sha256 + verified."

    return mcp


def _serve_stdio_legacy(mcp) -> None:
    """Serve stdio strictly in the legacy MCP initialize era (safe for OpenCode auto-probing)."""
    import anyio
    from mcp.server.lowlevel.server import NotificationOptions
    from mcp.server.runner import _serve_legacy_stream
    from mcp.server.stdio import stdio_server

    async def _run():
        low = mcp._mcp_server
        init_opts = low.create_initialization_options(
            notification_options=NotificationOptions(
                prompts_changed=True, resources_changed=True, tools_changed=True
            )
        )
        async with low.lifespan(low) as lifespan_state:
            async with stdio_server() as (read_stream, write_stream):
                try:
                    await _serve_legacy_stream(
                        low,
                        read_stream,
                        write_stream,
                        lifespan_state=lifespan_state,
                        session_id=None,
                        init_options=init_opts,
                        raise_exceptions=False,
                    )
                finally:
                    await write_stream.aclose()

    anyio.run(_run)


def _run_fastmcp(mcp, **kwargs) -> None:
    try:
        mcp.run(**kwargs, show_banner=False)
    except TypeError:
        mcp.run(**kwargs)


def main(argv: Optional[list] = None) -> int:
    import argparse
    os.environ.setdefault("FASTMCP_SHOW_SERVER_BANNER", "false")
    os.environ.setdefault("FASTMCP_CHECK_FOR_UPDATES", "off")
    p = argparse.ArgumentParser(prog="opendl-mcp", description="OpenDL MCP server (stdio default; --http for streamable-http)")
    p.add_argument("--root", default=os.environ.get("OPENDL_ROOT") or default_download_dir(), help="download root (allowed root)")
    p.add_argument("--db", default=os.environ.get("OPENDL_DB") or default_db_path())
    p.add_argument("--max-concurrent", type=int,
                   default=int(os.environ["OPENDL_MAX_CONCURRENT"]) if os.environ.get("OPENDL_MAX_CONCURRENT") else None,
                   help="max concurrent jobs (default: saved setting / 4)")
    p.add_argument("--connections", type=int,
                   default=int(os.environ["OPENDL_CONNECTIONS"]) if os.environ.get("OPENDL_CONNECTIONS") else None,
                   help="default connections per job (default: saved setting / 4)")
    p.add_argument("--http", action="store_true", help="streamable-http transport instead of stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--token", default=os.environ.get("OPENDL_MCP_TOKEN"), help="bearer token (required for http; stdio local-trusted)")
    p.add_argument("--allow-private", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_PRIVATE"), help="allow private/loopback hosts (DANGER)")
    p.add_argument("--allow-torrent", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_TORRENT"), help="allow magnet/.torrent (needs aria2c)")
    p.add_argument("--allowed-roots", nargs="*", default=None)
    p.add_argument("--protocol", default=os.environ.get("OPENDL_MCP_PROTOCOL", "auto"),
                   choices=["auto", "legacy"],
                   help="MCP handshake mode: 'legacy' avoids 2026-07-28 probe lockouts in OpenCode (default: auto)")
    args = p.parse_args(argv)

    if not _HAS_MCP:
        print("fastmcp not installed. pip install fastmcp  (or: pip install 'opendl[mcp]')", flush=True)
        return 1

    os.makedirs(args.root, exist_ok=True)
    http_token = args.token
    if args.http:
        loopback = ("127.0.0.1", "localhost", "::1")
        if args.host not in loopback and not http_token:
            print("ERROR: refusing to bind non-loopback HTTP without --token", flush=True)
            return 2
        if not http_token:
            tok_dir = os.path.dirname(os.path.abspath(args.db)) if args.db else os.path.abspath(args.root)
            http_token = _ensure_mcp_http_token(tok_dir, None)
            print(f"MCP HTTP token file: {os.path.join(tok_dir, 'opendl-mcp.token')}", flush=True)

    mgr = DownloadManager(
        download_dir=args.root, db_path=args.db,
        max_concurrent=args.max_concurrent, default_connections=args.connections,
    )
    mgr.start(allow_passive=True)
    mcp = build_mcp(
        mgr, token=http_token if args.http else None,
        allowed_roots=args.allowed_roots or [args.root],
        allow_private=args.allow_private, allow_torrent=args.allow_torrent,
    )
    try:
        if args.http:
            _run_fastmcp(mcp, transport="http", host=args.host, port=args.port)
        elif args.protocol == "legacy":
            try:
                _serve_stdio_legacy(mcp)
            except ImportError:
                _run_fastmcp(mcp)
        else:
            _run_fastmcp(mcp)  # stdio
    finally:
        mgr.stop()
        mgr.store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
