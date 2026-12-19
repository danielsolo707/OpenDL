"""OpenDL MCP server (FastMCP). Download manager for humans AND AI agents.

stdio (default) or streamable-http. Reuses DownloadManager.
Default MCP mode restricts execution to the internal HTTP(S) engine, redacts
DTOs (no full local paths, raw meta, or credential-bearing URLs), enforces
hard resource caps, and persists an immutable origin_policy on every MCP-created
job and schedule across all OpenDL processes.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from typing import Any, Optional

from .. import __version__
from ..core import DownloadManager, aria2c_available, default_db_path, default_download_dir, ytdlp_available
from ..core.errors import DownloadError, file_checksum
from ..core.fsutil import write_secret_file
from ..core.model import Queue, Schedule, Status
from ..core.net import is_loopback_host, parse_bytes, redact_url
from ..core.policy import (
    DEFAULT_MCP_MAX_BYTES_PER_JOB,
    DEFAULT_MCP_MAX_CONCURRENT,
    DEFAULT_MCP_MAX_CONNECTIONS,
    DEFAULT_MCP_MAX_RETRIES,
    DEFAULT_MCP_MAX_TOTAL_BYTES,
    DEFAULT_MCP_MIN_FREE_DISK_BYTES,
    build_mcp_origin_policy,
    check_policy_disk_budget,
    effective_origin_policy,
    validate_policy_backend,
    validate_policy_caps,
)
from .safety import (
    UnsafePath,
    UnsafeUrl,
    assert_inside_root,
    is_inside_root,
    validate_url,
)

FastMCP: Any = None
AccessToken: Any = None
TokenVerifier: Any = object
try:
    from fastmcp import FastMCP as _FastMCP
    from fastmcp.server.auth import AccessToken as _AccessToken
    from fastmcp.server.auth import TokenVerifier as _TokenVerifier
    FastMCP = _FastMCP
    AccessToken = _AccessToken
    TokenVerifier = _TokenVerifier
    _HAS_MCP = True
except Exception:  # noqa
    _HAS_MCP = False

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.I)


def mcp_available() -> bool:
    return _HAS_MCP


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return parse_bytes(v)


def _make_verifier(token: Optional[str]):
    if not token or not _HAS_MCP:
        return None

    class _StaticTokenVerifier(TokenVerifier):
        def __init__(self, expected: str):
            super().__init__()
            self.expected = expected

        async def verify_token(self, tok: str):
            if secrets.compare_digest(tok, self.expected):
                return AccessToken(token=tok, client_id="opendl-agent", scopes=[])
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
    write_secret_file(path, tok)
    return tok


def _rel_path_in_roots(path: Optional[str], roots: list[str]) -> Optional[str]:
    if not path:
        return None
    try:
        target = os.path.realpath(os.path.abspath(path))
    except OSError:
        target = os.path.abspath(path)
    for r in roots:
        if is_inside_root(r, target):
            r_real = os.path.realpath(os.path.abspath(r))
            try:
                rel = os.path.relpath(target, r_real)
            except ValueError:
                continue
            rel = rel.replace("\\", "/")
            return "." if rel == "." else rel
    return None


def _scrub_text(text: Optional[str], roots: list[str], extra_paths: tuple[str, ...] = ()) -> Optional[str]:
    if text is None:
        return None
    out = str(text)
    out = _URL_RE.sub(lambda m: redact_url(m.group(0), redact_query=True), out)
    prefixes = []
    for p in list(roots) + list(extra_paths):
        if p:
            ap = os.path.abspath(p)
            prefixes.append(ap)
            try:
                rp = os.path.realpath(ap)
                if rp != ap:
                    prefixes.append(rp)
            except OSError:
                pass
    for pref in sorted(set(prefixes), key=len, reverse=True):
        out = out.replace(pref, "<root>")
        out = out.replace(pref.replace("\\", "/"), "<root>")
    return out


def _redact_job(job, roots: list[str], extra_paths: tuple[str, ...] = ()) -> dict:
    """Return a strict, allowlisted MCP job DTO (no absolute paths, no raw meta, redacted URL)."""
    meta = job.meta if isinstance(job.meta, dict) else {}
    pol = effective_origin_policy(job)
    origin = (pol.get("origin") if pol else None) or (str(meta.get("origin")) if meta.get("origin") else "human")
    qinfo = meta.get("quarantine") if isinstance(meta.get("quarantine"), dict) else None
    q_rel = _rel_path_in_roots(qinfo.get("path"), roots) if qinfo else None
    dto = {
        "id": job.id,
        "url": redact_url(job.url, redact_query=True),
        "filename": job.filename,
        "rel_path": _rel_path_in_roots(job.dest, roots),
        "status": job.status.value,
        "priority": job.priority,
        "priority_label": job.priority_label,
        "queue": job.queue,
        "protocol": job.protocol,
        "backend": job.backend,
        "total": job.total,
        "downloaded": job.downloaded,
        "speed": job.speed,
        "progress": job.progress,
        "connections": job.connections,
        "speed_limit": job.speed_limit,
        "retries": job.retries,
        "checksum_type": job.checksum_type,
        "checksum": job.checksum,
        "category": job.category,
        "schedule_id": job.schedule_id,
        "created": job.created,
        "started": job.started,
        "finished": job.finished,
        "error": _scrub_text(job.error, roots, extra_paths),
        "file_missing": job.file_missing,
        "duration": job.duration,
        "avg_speed": job.avg_speed,
        "retry_count": job.retry_count,
        "origin": origin,
        "quarantined": bool(qinfo),
    }
    if q_rel is not None:
        dto["quarantine_rel_path"] = q_rel
    return dto


def _redact_queue(q) -> dict:
    return {
        "name": q.name,
        "concurrency": q.concurrency,
        "priority": q.priority,
        "speed_limit": q.speed_limit,
    }


def _redact_schedule(s) -> dict:
    pol = effective_origin_policy(s)
    return {
        "id": s.id,
        "target": s.target,
        "kind": s.kind,
        "at": s.at,
        "interval_seconds": s.interval_seconds,
        "days": list(s.days or []),
        "start": s.start,
        "stop": s.stop,
        "tz": s.tz,
        "enabled": bool(s.enabled),
        "queue": s.queue,
        "url": redact_url(s.url, redact_query=True) if s.url else None,
        "last_fired": s.last_fired,
        "origin": pol.get("origin") if pol else "human",
    }


def _redact_event(ev: dict, roots: list[str], extra_paths: tuple[str, ...] = ()) -> dict:
    raw_data = ev.get("data")
    parsed = None
    if isinstance(raw_data, dict):
        parsed = raw_data
    elif isinstance(raw_data, str) and raw_data.strip():
        try:
            obj = json.loads(raw_data)
            if isinstance(obj, dict):
                parsed = obj
        except Exception:
            parsed = None
    safe_data: dict = {}
    if parsed is not None:
        for k, v in parsed.items():
            kl = str(k).lower()
            if kl in ("dest", "path", "webhook", "aria2_args", "on_success", "on_stop", "origin_policy", "default_dir", "meta"):
                if kl in ("dest", "path") and isinstance(v, str):
                    rel = _rel_path_in_roots(v, roots)
                    if rel is not None:
                        safe_data["rel_path"] = rel
                continue
            if isinstance(v, str):
                safe_data[k] = _scrub_text(v, roots, extra_paths)
            elif isinstance(v, (int, float, bool)) or v is None:
                safe_data[k] = v
    return {
        "id": ev.get("id"),
        "type": ev.get("type"),
        "job_id": ev.get("job_id"),
        "queue": ev.get("queue"),
        "time": ev.get("time"),
        "data": safe_data,
    }


def build_mcp(
    mgr: DownloadManager,
    token: Optional[str] = None,
    allowed_roots: Optional[list] = None,
    allow_private: bool = False,
    allow_torrent: bool = False,
    *,
    allow_external_backends: bool = False,
    max_connections: int = DEFAULT_MCP_MAX_CONNECTIONS,
    max_retries: int = DEFAULT_MCP_MAX_RETRIES,
    max_concurrent: int = DEFAULT_MCP_MAX_CONCURRENT,
    max_bytes_per_job: int = DEFAULT_MCP_MAX_BYTES_PER_JOB,
    max_total_bytes: int = DEFAULT_MCP_MAX_TOTAL_BYTES,
    min_free_disk_bytes: int = DEFAULT_MCP_MIN_FREE_DISK_BYTES,
):
    if not _HAS_MCP:
        raise RuntimeError('fastmcp not installed; pip install "opendl-cli[mcp]" or pip install fastmcp')

    try:
        mcp = FastMCP("opendl", version=__version__, auth=_make_verifier(token))
    except TypeError:
        mcp = FastMCP("opendl", auth=_make_verifier(token))

    root = os.path.abspath(os.path.expanduser(mgr.download_dir))
    roots = [os.path.abspath(os.path.expanduser(r)) for r in (allowed_roots or [root])]
    extra_scrub = (mgr.download_dir, mgr.db_path, os.path.dirname(os.path.abspath(mgr.db_path)))

    mcp_policy = build_mcp_origin_policy(
        allowed_roots=roots,
        allow_private=allow_private,
        allow_torrent=allow_torrent,
        allow_external_backends=allow_external_backends,
        max_connections=max_connections,
        max_retries=max_retries,
        max_concurrent=max_concurrent,
        max_bytes_per_job=max_bytes_per_job,
        max_total_bytes=max_total_bytes,
        min_free_disk_bytes=min_free_disk_bytes,
    )
    allowed_schemes = tuple(mcp_policy["allowed_schemes"])
    eff_allow_torrent = bool(mcp_policy["allow_torrent"])

    def check_url(url: str) -> str:
        return validate_url(
            url,
            allowed_schemes=allowed_schemes,
            allow_private=allow_private,
            allow_torrent=eff_allow_torrent,
        )

    def _redirect_guard(u: str) -> bool:
        try:
            validate_url(
                u,
                allowed_schemes=allowed_schemes,
                allow_private=allow_private,
                allow_torrent=eff_allow_torrent,
            )
            return True
        except Exception:
            return False

    mgr.redirect_guard = _redirect_guard  # re-validate redirects (SSRF-via-redirect)

    def _confined_output(output: Optional[str]) -> str:
        if not output:
            os.makedirs(roots[0], exist_ok=True)
            return roots[0]
        expanded = os.path.expanduser(output)
        candidate = expanded if os.path.isabs(expanded) else os.path.join(root, expanded)
        cand_abs = os.path.abspath(candidate)
        for r in roots:
            if is_inside_root(r, cand_abs):
                os.makedirs(cand_abs, exist_ok=True)
                return cand_abs
        raise UnsafePath("output outside allowed roots")

    def _safe_config() -> dict:
        return {
            "ok": True,
            "version": __version__,
            "max_concurrent": min(mgr.max_concurrent, mcp_policy["max_concurrent"]),
            "default_connections": min(mgr.default_connections, mcp_policy["max_connections"]),
            "allowed_backends": list(mcp_policy["allowed_backends"]),
            "allow_external_backends": bool(allow_external_backends),
            "speed_limit": mgr.speed_limit,
            "auto_categorize": mgr.auto_categorize,
            "proxy_mode": getattr(mgr, "proxy_mode", "system"),
            "duplicate_policy": getattr(mgr, "duplicate_policy", "smart"),
            "allowed_roots_count": len(roots),
            "allow_private": bool(allow_private),
            "allow_torrent": eff_allow_torrent,
            "caps": {
                "max_connections": mcp_policy["max_connections"],
                "max_retries": mcp_policy["max_retries"],
                "max_concurrent": mcp_policy["max_concurrent"],
                "max_bytes_per_job": mcp_policy["max_bytes_per_job"],
                "max_total_bytes": mcp_policy["max_total_bytes"],
                "min_free_disk_bytes": mcp_policy["min_free_disk_bytes"],
            },
            "aria2c_available": aria2c_available() if allow_external_backends else False,
            "ytdlp_available": ytdlp_available() if allow_external_backends else False,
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
        connections: Optional[int] = None,
        speed_limit: int = 0,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        backend: str = "auto",
        retries: Optional[int] = None,
        schedule_id: Optional[str] = None,
        on_duplicate: Optional[str] = None,
    ) -> dict:
        """Add a download to the queue under the MCP origin policy. Returns a redacted receipt."""
        try:
            u = check_url(url)
            eff_backend = validate_policy_backend(mcp_policy, backend)
            c_val = min(4, mcp_policy["max_connections"]) if connections is None else max(1, int(connections))
            r_val = min(3, mcp_policy["max_retries"]) if retries is None else max(0, int(retries))
            validate_policy_caps(mcp_policy, connections=c_val, retries=r_val)
            out_dir = _confined_output(output)
            check_policy_disk_budget(mcp_policy, out_dir, projected_bytes=0)
            job = mgr.add(
                u,
                filename=filename,
                dest_dir=out_dir,
                queue=queue,
                priority=priority,
                connections=c_val,
                speed_limit=max(0, int(speed_limit)),
                checksum=checksum,
                checksum_type=checksum_type,
                backend=eff_backend,
                retries=r_val,
                schedule_id=schedule_id,
                meta={
                    "origin": "mcp",
                    "actor": "opendl-mcp",
                    "mcp_allow_private": bool(allow_private),
                    "mcp_allow_torrent": eff_allow_torrent,
                },
                on_duplicate=on_duplicate or "policy",
                origin_policy=mcp_policy,
            )
            return {
                "ok": True,
                "id": job.id,
                "status": job.status.value,
                "filename": job.filename,
                "rel_path": _rel_path_in_roots(job.dest, roots),
                "queue": job.queue,
                "total": job.total,
                "protocol": job.protocol,
                "backend": job.backend,
                "duplicate": bool(getattr(job, "_duplicate", False)),
                "action": getattr(job, "_duplicate_action", "queued"),
            }
        except (UnsafeUrl, UnsafePath, ValueError, DownloadError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

    @mcp.tool
    async def opendl_fetch(
        url: str,
        output: Optional[str] = None,
        connections: Optional[int] = None,
        speed_limit: int = 0,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        backend: str = "auto",
        retries: Optional[int] = None,
        on_duplicate: Optional[str] = None,
    ) -> dict:
        """One-shot download under the MCP origin policy. Returns redacted rel_path + filename + sha256 + size + verified."""
        try:
            u = check_url(url)
            eff_backend = validate_policy_backend(mcp_policy, backend)
            c_val = min(4, mcp_policy["max_connections"]) if connections is None else max(1, int(connections))
            r_val = min(3, mcp_policy["max_retries"]) if retries is None else max(0, int(retries))
            validate_policy_caps(mcp_policy, connections=c_val, retries=r_val)
            out_dir = _confined_output(output)
            check_policy_disk_budget(mcp_policy, out_dir, projected_bytes=0)
            dest = await asyncio.to_thread(
                mgr.fetch,
                u,
                dest_dir=out_dir,
                connections=c_val,
                speed_limit=max(0, int(speed_limit)),
                checksum=checksum,
                checksum_type=checksum_type,
                backend=eff_backend,
                retries=r_val,
                meta={
                    "origin": "mcp",
                    "actor": "opendl-mcp",
                    "mcp_allow_private": bool(allow_private),
                    "mcp_allow_torrent": eff_allow_torrent,
                },
                on_duplicate=on_duplicate or "policy",
                origin_policy=mcp_policy,
            )
            rel = _rel_path_in_roots(dest, roots)
            if rel is None:
                return {"ok": False, "error": "downloaded file is outside allowed roots"}
            size = os.path.getsize(dest)
            sha = file_checksum(dest, "sha256")
            verified = None
            if checksum:
                verified = file_checksum(dest, checksum_type).lower() == checksum.lower()
            actual_backend = eff_backend
            if eff_backend == "auto":
                for j in reversed(mgr.list()):
                    if j.dest and os.path.abspath(j.dest) == os.path.abspath(dest):
                        actual_backend = mgr.pick_engine(j).name
                        break
            return {
                "ok": True,
                "rel_path": rel,
                "filename": os.path.basename(dest),
                "size": size,
                "sha256": sha,
                "checksum_type": checksum_type if checksum else None,
                "checksum_verified": verified,
                "backend": actual_backend,
            }
        except (UnsafeUrl, UnsafePath, ValueError, DownloadError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}
        except Exception as e:  # noqa
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

    @mcp.tool
    def opendl_ls(status: Optional[str] = None, queue: Optional[str] = None) -> dict:
        """List downloads (redacted DTOs). `status` in queued/active/paused/completed/failed/canceled."""
        jobs = [_redact_job(j, roots, extra_scrub) for j in mgr.list(status=status, queue=queue)]
        return {"ok": True, "count": len(jobs), "jobs": jobs}

    @mcp.tool
    def opendl_status(id: str) -> dict:
        """Status of one job by id (redacted DTO)."""
        j = mgr.get(id)
        return {"ok": bool(j), "job": _redact_job(j, roots, extra_scrub) if j else None}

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
        try:
            if url:
                url = check_url(url)
            return {"ok": mgr.refresh(id, url)}
        except (UnsafeUrl, DownloadError, ValueError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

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
        """Create/update a named queue (concurrency capped by MCP policy, no shell hooks)."""
        try:
            if not name or not name.strip():
                return {"ok": False, "error": "queue name required"}
            capped_conc = max(1, min(int(concurrency), mcp_policy["max_concurrent"]))
            existing = mgr.store.get_queue(name.strip())
            mgr.add_queue(Queue(
                name=name.strip(),
                concurrency=capped_conc,
                priority=existing.priority if existing else 0,
                speed_limit=max(0, int(speed_limit)),
                default_dir=existing.default_dir if existing else None,
                on_success=existing.on_success if existing else None,
                on_stop=existing.on_stop if existing else None,
            ))
            return {"ok": True, "queue": name.strip(), "concurrency": capped_conc}
        except (ValueError, TypeError) as e:
            return {"ok": False, "error": str(e)}

    @mcp.tool
    def opendl_queue_ls() -> dict:
        """List queues (redacted: no local dirs or shell hooks)."""
        return {"ok": True, "queues": [_redact_queue(q) for q in mgr.list_queues()]}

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
        """Edit fields of an existing download job (enforces MCP origin policy)."""
        try:
            if url:
                url = check_url(url)
            if backend is not None:
                backend = validate_policy_backend(mcp_policy, backend)
            if connections is not None:
                validate_policy_caps(mcp_policy, connections=max(1, int(connections)))
            ok = mgr.update_job(
                id,
                url=url,
                priority=priority,
                queue=queue,
                connections=connections,
                speed_limit=speed_limit,
                backend=backend,
                category=category,
            )
            return {"ok": ok}
        except (UnsafeUrl, DownloadError, ValueError, TypeError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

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
        kind: str = "at",
        at: Optional[str] = None,
        interval_seconds: int = 0,
        target: str = "default",
        url: Optional[str] = None,
        queue: str = "default",
        start: Optional[str] = None,
        stop: Optional[str] = None,
        days: Optional[list] = None,
        tz: str = "UTC",
    ) -> dict:
        """Add schedule carrying the immutable MCP origin policy. kind: at|daily|weekly|interval."""
        try:
            if kind not in ("at", "daily", "weekly", "interval"):
                return {"ok": False, "error": f"invalid schedule kind: {kind!r}"}
            u = check_url(url) if url else None
            s = Schedule(
                target=target,
                kind=kind,
                at=at,
                interval_seconds=max(0, int(interval_seconds)),
                days=days or [],
                start=start,
                stop=stop,
                tz=tz,
                queue=queue,
                url=u,
                origin_policy=dict(mcp_policy),
            )
            mgr.add_schedule(s)
            return {"ok": True, "id": s.id}
        except (UnsafeUrl, ValueError, TypeError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

    @mcp.tool
    def opendl_schedule_ls() -> dict:
        """List schedules (redacted)."""
        return {"ok": True, "schedules": [_redact_schedule(s) for s in mgr.list_schedules()]}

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
        """Recent events (redacted)."""
        evs = [_redact_event(e, roots, extra_scrub) for e in mgr.store.list_events(max(1, min(int(limit), 500)))]
        return {"ok": True, "events": evs}

    @mcp.tool
    def opendl_config() -> dict:
        """Effective MCP config and resource caps (no secrets or host paths)."""
        return _safe_config()

    @mcp.tool
    def opendl_checksum(path: str, checksum_type: str = "sha256") -> dict:
        """Compute checksum of a completed file inside allowed roots. No arbitrary local read."""
        try:
            expanded = os.path.expanduser(path)
            cand = expanded if os.path.isabs(expanded) else os.path.join(root, expanded)
            cand_abs = os.path.abspath(cand)
            for r in roots:
                if is_inside_root(r, cand_abs):
                    target = assert_inside_root(r, cand_abs)
                    if not os.path.isfile(target):
                        return {"ok": False, "error": "not a file"}
                    return {
                        "ok": True,
                        "rel_path": _rel_path_in_roots(target, roots),
                        "filename": os.path.basename(target),
                        "checksum_type": checksum_type,
                        "checksum": file_checksum(target, checksum_type),
                    }
            return {"ok": False, "error": "path outside allowed roots"}
        except (UnsafePath, ValueError, OSError) as e:
            return {"ok": False, "error": _scrub_text(str(e), roots, extra_scrub)}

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
        return json.dumps([_redact_job(j, roots, extra_scrub) for j in mgr.list()], ensure_ascii=False)

    @mcp.resource("opendl://jobs/{id}")
    def res_job(id: str) -> str:
        j = mgr.get(id)
        return json.dumps(_redact_job(j, roots, extra_scrub) if j else {"error": "not found"}, ensure_ascii=False)

    @mcp.resource("opendl://queues")
    def res_queues() -> str:
        return json.dumps([_redact_queue(q) for q in mgr.list_queues()], ensure_ascii=False)

    @mcp.resource("opendl://schedules")
    def res_schedules() -> str:
        return json.dumps([_redact_schedule(s) for s in mgr.list_schedules()], ensure_ascii=False)

    @mcp.resource("opendl://events")
    def res_events() -> str:
        evs = [_redact_event(e, roots, extra_scrub) for e in mgr.store.list_events(100)]
        return json.dumps(evs, ensure_ascii=False)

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
        return f"Call opendl_status('{id}') and opendl_checksum on its rel_path; report size + sha256 + verified."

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
                   default=int(os.environ["OPENDL_MAX_CONCURRENT"]) if os.environ.get("OPENDL_MAX_CONCURRENT") else DEFAULT_MCP_MAX_CONCURRENT,
                   help=f"max concurrent MCP jobs (default: {DEFAULT_MCP_MAX_CONCURRENT})")
    p.add_argument("--connections", type=int,
                   default=int(os.environ["OPENDL_CONNECTIONS"]) if os.environ.get("OPENDL_CONNECTIONS") else None,
                   help="default connections per job (capped by --max-connections)")
    p.add_argument("--max-connections", type=int,
                   default=_env_int("OPENDL_MCP_MAX_CONNECTIONS", DEFAULT_MCP_MAX_CONNECTIONS),
                   help=f"hard cap on connections per MCP job (default: {DEFAULT_MCP_MAX_CONNECTIONS})")
    p.add_argument("--max-retries", type=int,
                   default=_env_int("OPENDL_MCP_MAX_RETRIES", DEFAULT_MCP_MAX_RETRIES),
                   help=f"hard cap on retries per MCP job (default: {DEFAULT_MCP_MAX_RETRIES})")
    p.add_argument("--max-job-bytes", default=str(_env_int("OPENDL_MCP_MAX_JOB_BYTES", DEFAULT_MCP_MAX_BYTES_PER_JOB)),
                   help="hard cap on bytes per MCP download (e.g. 512M)")
    p.add_argument("--max-total-bytes", default=str(_env_int("OPENDL_MCP_MAX_TOTAL_BYTES", DEFAULT_MCP_MAX_TOTAL_BYTES)),
                   help="hard cap on total bytes inside MCP allowed roots (e.g. 2G)")
    p.add_argument("--min-free-disk-bytes", default=str(_env_int("OPENDL_MCP_MIN_FREE_DISK_BYTES", DEFAULT_MCP_MIN_FREE_DISK_BYTES)),
                   help="minimum free disk headroom required for MCP downloads (e.g. 256M)")
    p.add_argument("--http", action="store_true", help="streamable-http transport instead of stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--token", default=os.environ.get("OPENDL_MCP_TOKEN"), help="bearer token (required for http; stdio local-trusted)")
    p.add_argument("--allow-private", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_PRIVATE"), help="allow private/loopback hosts (DANGER)")
    p.add_argument("--allow-external-backends", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_EXTERNAL_BACKENDS"),
                   help="allow external backends (aria2/yt-dlp/qBittorrent) in MCP mode (off by default)")
    p.add_argument("--allow-torrent", action="store_true", default=_env_bool("OPENDL_MCP_ALLOW_TORRENT"),
                   help="allow magnet/.torrent (requires --allow-external-backends and aria2c)")
    p.add_argument("--allowed-roots", nargs="*", default=None)
    p.add_argument("--protocol", default=os.environ.get("OPENDL_MCP_PROTOCOL", "auto"),
                   choices=["auto", "legacy"],
                   help="MCP handshake mode: 'legacy' avoids 2026-07-28 probe lockouts in OpenCode (default: auto)")
    args = p.parse_args(argv)

    if not _HAS_MCP:
        print('fastmcp not installed. pip install fastmcp  (or: pip install "opendl-cli[mcp]")', flush=True)
        return 1

    root_dir = os.path.abspath(os.path.expanduser(args.root))
    db_path = os.path.abspath(os.path.expanduser(args.db))
    roots = [os.path.abspath(os.path.expanduser(r)) for r in (args.allowed_roots or [root_dir])]
    os.makedirs(root_dir, exist_ok=True)
    http_token = args.token
    if args.http:
        if not is_loopback_host(args.host) and not http_token:
            print("ERROR: refusing to bind non-loopback HTTP without --token", flush=True)
            return 2
        if not http_token:
            tok_dir = os.path.dirname(db_path) if db_path else root_dir
            http_token = _ensure_mcp_http_token(tok_dir, None)
            print(f"MCP HTTP token file: {os.path.join(tok_dir, 'opendl-mcp.token')}", flush=True)

    mgr = DownloadManager(
        download_dir=root_dir,
        db_path=db_path,
        max_concurrent=args.max_concurrent,
        default_connections=args.connections,
    )
    mgr.start(allow_passive=True)
    mcp = build_mcp(
        mgr,
        token=http_token if args.http else None,
        allowed_roots=roots,
        allow_private=args.allow_private,
        allow_torrent=args.allow_torrent,
        allow_external_backends=args.allow_external_backends,
        max_connections=args.max_connections,
        max_retries=args.max_retries,
        max_concurrent=args.max_concurrent or DEFAULT_MCP_MAX_CONCURRENT,
        max_bytes_per_job=parse_bytes(args.max_job_bytes),
        max_total_bytes=parse_bytes(args.max_total_bytes),
        min_free_disk_bytes=parse_bytes(args.min_free_disk_bytes),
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
