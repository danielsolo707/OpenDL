"""Persistent origin-policy enforcement for untrusted/agent-created jobs and schedules.

Once attached to a Job or Schedule in SQLite, an origin policy travels with that
record across every OpenDL process (MCP, daemon, CLI, worker, scheduler) so no
later process can widen allowed backends, hosts/schemes, output roots, hooks,
stored credentials, or resource caps.
"""
from __future__ import annotations

import os
import shutil
from typing import Optional

from .errors import DownloadError

INTERNAL_BACKENDS = ("http",)
EXTERNAL_BACKENDS = ("aria2", "ytdlp", "qbittorrent")
ALL_BACKENDS = INTERNAL_BACKENDS + EXTERNAL_BACKENDS

DEFAULT_MCP_MAX_CONNECTIONS = 8
DEFAULT_MCP_MAX_RETRIES = 5
DEFAULT_MCP_MAX_CONCURRENT = 4
DEFAULT_MCP_MAX_BYTES_PER_JOB = 512 * 1024 * 1024  # 512 MiB
DEFAULT_MCP_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MCP_MIN_FREE_DISK_BYTES = 256 * 1024 * 1024  # 256 MiB


def normalize_backend_name(backend: Optional[str]) -> str:
    b = (backend or "auto").strip().lower()
    if b in ("native", "http"):
        return "http"
    if b in ("ytdlp", "yt-dlp"):
        return "ytdlp"
    if b in ("qbittorrent", "qb"):
        return "qbittorrent"
    return b or "auto"


def build_mcp_origin_policy(
    *,
    allowed_roots: list[str],
    allow_private: bool = False,
    allow_fake_ip: bool = False,
    allow_torrent: bool = False,
    allow_external_backends: bool = False,
    max_connections: int = DEFAULT_MCP_MAX_CONNECTIONS,
    max_retries: int = DEFAULT_MCP_MAX_RETRIES,
    max_concurrent: int = DEFAULT_MCP_MAX_CONCURRENT,
    max_bytes_per_job: int = DEFAULT_MCP_MAX_BYTES_PER_JOB,
    max_total_bytes: int = DEFAULT_MCP_MAX_TOTAL_BYTES,
    min_free_disk_bytes: int = DEFAULT_MCP_MIN_FREE_DISK_BYTES,
) -> dict:
    roots = [os.path.abspath(os.path.expanduser(str(r))) for r in (allowed_roots or []) if str(r).strip()]
    backends = list(ALL_BACKENDS) if allow_external_backends else list(INTERNAL_BACKENDS)
    eff_torrent = bool(allow_torrent and allow_external_backends)
    schemes = ["http", "https", "magnet"] if eff_torrent else ["http", "https"]
    return {
        "version": 1,
        "origin": "mcp",
        "allowed_backends": backends,
        "allowed_schemes": schemes,
        "allow_private": bool(allow_private),
        "allow_fake_ip": bool(allow_fake_ip),
        "allow_torrent": eff_torrent,
        "allow_embedded_credentials": False,
        "allow_hooks": False,
        "allow_post_process": False,
        "allow_aria2_args": False,
        "allow_stored_auth": False,
        "allowed_roots": roots,
        "max_connections": max(1, int(max_connections)),
        "max_retries": max(0, int(max_retries)),
        "max_concurrent": max(1, int(max_concurrent)),
        "max_bytes_per_job": max(1, int(max_bytes_per_job)),
        "max_total_bytes": max(1, int(max_total_bytes)),
        "min_free_disk_bytes": max(0, int(min_free_disk_bytes)),
    }


def effective_origin_policy(obj) -> Optional[dict]:
    """Return the immutable origin policy for a Job or Schedule, synthesizing safe defaults for legacy MCP rows."""
    pol = getattr(obj, "origin_policy", None)
    if isinstance(pol, dict) and pol:
        return dict(pol)
    meta = getattr(obj, "meta", None)
    if isinstance(meta, dict) and meta.get("origin") == "mcp":
        dest = getattr(obj, "dest", None)
        roots = [os.path.dirname(os.path.abspath(dest))] if dest else []
        return build_mcp_origin_policy(
            allowed_roots=roots,
            allow_private=bool(meta.get("mcp_allow_private", False)),
            allow_fake_ip=bool(meta.get("mcp_allow_fake_ip", False)),
            allow_torrent=False,
            allow_external_backends=False,
        )
    return None


def validate_policy_url(policy: dict, url: str) -> str:
    from ..mcp.safety import UnsafeUrl, validate_url
    schemes = tuple(policy.get("allowed_schemes") or ("http", "https"))
    allow_private = bool(policy.get("allow_private", False))
    allow_torrent = bool(policy.get("allow_torrent", False))
    allow_creds = bool(policy.get("allow_embedded_credentials", False))
    try:
        return validate_url(
            url,
            allowed_schemes=schemes,
            allow_private=allow_private,
            allow_torrent=allow_torrent,
            allow_embedded_credentials=allow_creds,
            allow_fake_ip=bool(policy.get("allow_fake_ip", False)),
        )
    except UnsafeUrl as exc:
        raise DownloadError(f"blocked by origin policy: {exc}") from exc


def policy_redirect_guard(policy: dict):
    def _guard(u: str) -> bool:
        try:
            validate_policy_url(policy, u)
            return True
        except Exception:
            return False

    return _guard


def validate_policy_backend(policy: dict, backend: Optional[str]) -> str:
    allowed = [normalize_backend_name(b) for b in (policy.get("allowed_backends") or ["http"])]
    allowed_set = set(allowed)
    norm = normalize_backend_name(backend)
    if norm == "auto":
        if allowed_set == {"http"}:
            return "http"
        return "auto"
    if norm not in allowed_set:
        raise DownloadError(
            f"backend {backend!r} is disabled by origin policy (allowed: {', '.join(sorted(allowed_set))})"
        )
    return norm


def validate_policy_path(policy: dict, path: str) -> str:
    from ..mcp.safety import is_inside_root
    roots = policy.get("allowed_roots") or []
    abs_path = os.path.abspath(os.path.expanduser(path))
    if not roots:
        raise DownloadError("origin policy has no allowed_roots configured")
    for root in roots:
        if is_inside_root(root, abs_path):
            return abs_path
    raise DownloadError(f"path outside origin policy allowed roots: {os.path.basename(abs_path)}")


def validate_policy_caps(
    policy: dict,
    *,
    connections: Optional[int] = None,
    retries: Optional[int] = None,
) -> None:
    max_conn = policy.get("max_connections")
    if connections is not None and max_conn is not None and int(connections) > int(max_conn):
        raise DownloadError(f"connections ({connections}) exceeds origin policy cap ({max_conn})")
    max_ret = policy.get("max_retries")
    if retries is not None and max_ret is not None and int(retries) > int(max_ret):
        raise DownloadError(f"retries ({retries}) exceeds origin policy cap ({max_ret})")


def _roots_used_bytes(roots: list[str], *, exclude_paths: set[str] | None = None) -> int:
    excl = {os.path.normcase(os.path.abspath(p)) for p in (exclude_paths or set()) if p}
    seen_roots: list[str] = []
    for r in roots:
        nr = os.path.normcase(os.path.abspath(r))
        if not any(nr == s or nr.startswith(s + os.sep) for s in seen_roots):
            seen_roots.append(nr)
    total = 0
    for r in seen_roots:
        if not os.path.isdir(r):
            continue
        for cur_root, _dirs, files in os.walk(r):
            for name in files:
                fp = os.path.join(cur_root, name)
                if os.path.normcase(os.path.abspath(fp)) in excl:
                    continue
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    return total


def _existing_ancestor(path: str) -> str:
    cur = os.path.abspath(path)
    while cur and not os.path.exists(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return cur or "."


def check_policy_disk_budget(
    policy: dict,
    target_path: str,
    projected_bytes: int = 0,
    *,
    exclude_path: Optional[str] = None,
) -> None:
    """Enforce per-job byte cap, total allowed-root byte cap, and minimum free disk bytes."""
    proj = max(0, int(projected_bytes or 0))
    max_job = policy.get("max_bytes_per_job")
    if max_job is not None and int(max_job) > 0 and proj > int(max_job):
        raise DownloadError(f"download size {proj} exceeds origin policy per-job cap ({int(max_job)} bytes)")

    min_free = policy.get("min_free_disk_bytes")
    if min_free is not None and int(min_free) > 0:
        try:
            usage = shutil.disk_usage(_existing_ancestor(target_path))
            # Check remaining free space if this download completes.
            if usage.free < int(min_free) or (proj > 0 and usage.free - proj < int(min_free)):
                raise DownloadError(
                    f"insufficient free disk space for origin policy (free={usage.free}, required_headroom={int(min_free)})"
                )
        except DownloadError:
            raise
        except OSError:
            pass

    max_total = policy.get("max_total_bytes")
    roots = policy.get("allowed_roots") or []
    if max_total is not None and int(max_total) > 0 and roots:
        excl = set()
        if exclude_path:
            excl.add(exclude_path)
            excl.add(exclude_path + ".part")
            excl.add(exclude_path + ".opendl")
        used = _roots_used_bytes(roots, exclude_paths=excl)
        if used + proj > int(max_total):
            raise DownloadError(
                f"total bytes in allowed roots ({used} + {proj}) exceeds origin policy cap ({int(max_total)} bytes)"
            )
