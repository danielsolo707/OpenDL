"""OpenDL MCP server (FastMCP). Download manager for humans AND AI agents.

stdio (default) or streamable-http. Reuses DownloadManager. Safe for untrusted agents.
"""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from typing import Optional

from . import __version__
from .core import DownloadManager
from .engine.http import file_checksum
from .mcp_safety import (
    UnsafePath,
    UnsafeUrl,
    assert_inside_root,
    redact,
    safe_output_path,
    validate_url,
)
from .model import Schedule, Status
from .probe import sanitize_filename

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


def build_mcp(mgr: DownloadManager, token: Optional[str] = None, allowed_roots: Optional[list] = None,
              allow_private: bool = False, allow_torrent: bool = False):
    if not _HAS_MCP:
        raise RuntimeError("fastmcp not installed; pip install 'opendl[mcp]' or pip install fastmcp")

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

    def _confined_output(output: Optional[str]) -> str:
        if not output:
            return root
        # agent output must stay inside an allowed root
        candidate = output if os.path.isabs(output) else os.path.join(root, output)
        cand_abs = os.path.abspath(candidate)
        for r in roots:
            if cand_abs == r or cand_abs.startswith(r + os.sep):
                os.makedirs(cand_abs, exist_ok=True)
                return cand_abs
        raise UnsafePath(f"output outside allowed roots: {output}")

    # ---------------- tools ----------------
    @mcp.tool
    def opendl_add(
        url: str,
        output: Optional[str] = None,
        queue: str = "default",
        priority: int = 0,
        connections: int = 4,
        speed_limit: int = 0,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        backend: str = "auto",
        retries: int = 3,
        schedule_id: Optional[str] = None,
    ) -> dict:
        """Add a download to the queue. URL scheme allowlisted; SSRF-safe; output confined to allowed roots. Returns safe receipt."""
        try:
            u = check_url(url)
            out_dir = _confined_output(output)
            job = mgr.add(u, dest_dir=out_dir, queue=queue, priority=priority, connections=connections,
                          speed_limit=max(0, int(speed_limit)), checksum=checksum, checksum_type=checksum_type,
                          backend=backend, retries=max(0, int(retries)), schedule_id=schedule_id)
            return {"ok": True, "id": job.id, "status": job.status.value, "filename": job.filename,
                    "queue": job.queue, "total": job.total, "protocol": job.protocol}
        except (UnsafeUrl, UnsafePath, ValueError) as e:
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
    ) -> dict:
        """One-shot download (no persistent queue entry kept for scheduling). Returns dest + sha256 + size + verified. Safe."""
        try:
            u = check_url(url)
            out_dir = _confined_output(output)
            dest = await asyncio.to_thread(
                mgr.fetch, u, dest_dir=out_dir, connections=max(1, int(connections)),
                speed_limit=max(0, int(speed_limit)), checksum=checksum, checksum_type=checksum_type, backend=backend)
            size = os.path.getsize(dest)
            sha = file_checksum(dest, "sha256")
            verified = bool(checksum) is False or sha.lower() == (checksum or "").lower()
            return {"ok": True, "dest": dest, "filename": os.path.basename(dest), "size": size,
                    "sha256": sha, "checksum_verified": (not checksum) or verified, "backend": backend}
        except (UnsafeUrl, UnsafePath, ValueError) as e:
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
        """Remove a download record. `purge=true` also deletes the downloaded file. `purge` requires explicit true."""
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
        from .model import Queue
        mgr.add_queue(Queue(name=name, concurrency=max(1, int(concurrency)), speed_limit=max(0, int(speed_limit))))
        return {"ok": True, "queue": name}

    @mcp.tool
    def opendl_queue_ls() -> dict:
        """List queues."""
        return {"ok": True, "queues": [q.__dict__ for q in mgr.list_queues()]}

    @mcp.tool
    def opendl_schedule_add(
        kind: str = "at", at: Optional[str] = None, interval_seconds: int = 0, target: str = "default",
        url: Optional[str] = None, queue: str = "default", start: Optional[str] = None, stop: Optional[str] = None,
        days: Optional[list] = None, tz: str = "UTC",
    ) -> dict:
        """Add schedule. kind: at|daily|weekly|interval. `url` (if any) is checked safe. `at`: ISO or HH:MM."""
        u = None
        if url:
            u = check_url(url)
        s = Schedule(target=target, kind=kind, at=at, interval_seconds=max(0, int(interval_seconds)),
                     days=days or [], start=start, stop=stop, tz=tz, queue=queue, url=u)
        mgr.add_schedule(s)
        return {"ok": True, "id": s.id}

    @mcp.tool
    def opendl_schedule_ls() -> dict:
        """List schedules."""
        return {"ok": True, "schedules": [s.to_dict() for s in mgr.list_schedules()]}

    @mcp.tool
    def opendl_schedule_rm(id: str) -> dict:
        """Remove a schedule."""
        mgr.remove_schedule(id); return {"ok": True}

    @mcp.tool
    def opendl_events(limit: int = 50) -> dict:
        """Recent events (queued/started/completed/failed/canceled/paused/resumed/...)."""
        return {"ok": True, "events": mgr.store.list_events(max(1, min(int(limit), 500)))}

    @mcp.tool
    def opendl_config() -> dict:
        """Effective config (no secrets)."""
        from .core import aria2c_available, ytdlp_available
        return {"ok": True, "version": __version__, "download_dir": mgr.download_dir, "db": mgr.db_path,
                "max_concurrent": mgr.max_concurrent, "default_connections": mgr.default_connections,
                "backend": mgr.backend, "speed_limit": mgr.speed_limit, "auto_categorize": mgr.auto_categorize,
                "allowed_roots": roots, "allow_private": allow_private, "allow_torrent": allow_torrent,
                "aria2c_available": aria2c_available(), "ytdlp_available": ytdlp_available(),
                "schema": "opendl.mcp.v1"}

    @mcp.tool
    def opendl_checksum(path: str, checksum_type: str = "sha256") -> dict:
        """Compute checksum of a completed file inside allowed roots. No arbitrary local read."""
        try:
            # resolve against roots; confine
            cand = path if os.path.isabs(path) else os.path.join(root, path)
            cand_abs = os.path.abspath(cand)
            for r in roots:
                if cand_abs == r or cand_abs.startswith(r + os.sep):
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
        return json.dumps(redact(mgr.__dict__, keys=("token", "secret", "password", "key")) , default=str)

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
        if not j or not j.dest or not os.path.isfile(j.dest):
            return json.dumps({"error": "no completed file"})
        dest_abs = os.path.abspath(j.dest)
        for r in roots:
            if dest_abs == r or dest_abs.startswith(r + os.sep):
                with open(dest_abs, "rb") as f:
                    data = f.read()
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


def _scheme_ok(url: str) -> bool:
    from urllib.parse import urlparse
    return urlparse(url).scheme.lower() in ("http", "https", "magnet")


def main(argv: Optional[list] = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="opendl-mcp", description="OpenDL MCP server (stdio default; --http for streamable-http)")
    p.add_argument("--root", default=os.environ.get("OPENDL_ROOT", os.path.join(os.getcwd(), "Downloads")), help="download root (allowed root)")
    p.add_argument("--db", default=os.environ.get("OPENDL_DB"))
    p.add_argument("--max-concurrent", type=int, default=int(os.environ.get("OPENDL_MAX_CONCURRENT", "4")))
    p.add_argument("--connections", type=int, default=int(os.environ.get("OPENDL_CONNECTIONS", "4")))
    p.add_argument("--http", action="store_true", help="streamable-http transport instead of stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--token", default=os.environ.get("OPENDL_MCP_TOKEN"), help="bearer token (required for http; stdio local-trusted)")
    p.add_argument("--allow-private", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_PRIVATE"), help="allow private/loopback hosts (DANGER)")
    p.add_argument("--allow-torrent", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_TORRENT"), help="allow magnet/.torrent (needs aria2c)")
    p.add_argument("--allowed-roots", nargs="*", default=None)
    args = p.parse_args(argv)

    if not _HAS_MCP:
        print("fastmcp not installed. pip install fastmcp  (or: pip install 'opendl[mcp]')", flush=True)
        return 1

    os.makedirs(args.root, exist_ok=True)
    mgr = DownloadManager(download_dir=args.root, db_path=args.db,
                          max_concurrent=args.max_concurrent, default_connections=args.connections)
    mgr.start()
    mcp = build_mcp(mgr, token=args.token if args.http else None,
                    allowed_roots=args.allowed_roots or [args.root],
                    allow_private=args.allow_private, allow_torrent=args.allow_torrent)
    try:
        if args.http:
            if args.host not in ("127.0.0.1", "localhost", "::1") and not args.token:
                print("WARNING: binding non-loopback http without --token", flush=True)
            mcp.run(transport="http", host=args.host, port=args.port)
        else:
            mcp.run()  # stdio
    finally:
        mgr.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

