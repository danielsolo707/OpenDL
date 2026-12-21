"""Update checking, release checksum helpers, and guarded opt-in upgrade logic.

By default OpenDL only checks and notifies (`update_policy="notify"`). Automatic
updates run only when the user explicitly opts in during `opendl setup` (and
never during an active download). Set `OPENDL_NO_UPDATE_CHECK=1` to disable
background update checks completely.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from .. import __version__
from .errors import format_user_error
from .manager import default_state_dir
from .setup import detect_install_env

DEFAULT_PYPI_API = "https://pypi.org/pypi/opendl-cli/json"
DEFAULT_RELEASE_API = "https://api.github.com/repos/danielsolo707/OpenDL/releases"
DEFAULT_CHECK_INTERVAL_SECONDS = 24 * 3600


def update_checks_disabled() -> bool:
    return os.environ.get("OPENDL_NO_UPDATE_CHECK", "").strip().lower() in ("1", "true", "yes", "on")


def parse_version(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", value or "")
    return tuple(int(p) for p in parts[:4]) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def _fetch_json(endpoint: str, *, accept: str, timeout: float) -> Any:
    req = urllib.request.Request(endpoint, headers={"Accept": accept, "User-Agent": f"OpenDL/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_github_releases_payload(payload: Any) -> tuple[Optional[str], Optional[str], bool]:
    """Handle either `/releases/latest` (dict) or `/releases` (list, incl. prereleases)."""
    if isinstance(payload, dict):
        tag = str(payload.get("tag_name") or payload.get("name") or "").lstrip("v")
        return (tag or None, payload.get("html_url"), bool(payload.get("prerelease")))
    if isinstance(payload, list):
        candidates: list[tuple[tuple[int, ...], str, Optional[str], bool]] = []
        for rel in payload:
            if not isinstance(rel, dict) or rel.get("draft"):
                continue
            tag = str(rel.get("tag_name") or rel.get("name") or "").lstrip("v")
            if not tag:
                continue
            ver = parse_version(tag)
            candidates.append((ver, tag, rel.get("html_url"), bool(rel.get("prerelease"))))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            _ver, tag, html_url, is_pre = candidates[0]
            return (tag, html_url, is_pre)
    return (None, None, False)


def check_for_update(url: str | None = None, timeout: float = 5.0) -> dict[str, Any]:
    """Return update status using PyPI JSON API (with GitHub `/releases` fallback).

    Unlike GitHub's `/releases/latest` (which skips pre-releases and returns 404
    while `v0.*` alpha releases are tagged `--prerelease`), PyPI and `/releases`
    accurately report the newest published `opendl-cli` version.
    """
    if update_checks_disabled() and not url:
        return {
            "current": __version__,
            "latest": None,
            "update_available": False,
            "release_url": None,
            "source": "disabled",
            "error": None,
            "message": "Update checks are disabled via OPENDL_NO_UPDATE_CHECK=1.",
        }

    custom_release_api = url or os.environ.get("OPENDL_RELEASE_API", "").strip() or None
    pypi_url = os.environ.get("OPENDL_PYPI_API", DEFAULT_PYPI_API).strip()
    errors: list[str] = []

    if custom_release_api is None:
        try:
            data = _fetch_json(pypi_url, accept="application/json", timeout=timeout)
            info = data.get("info") if isinstance(data, dict) else {}
            latest = str((info or {}).get("version") or "").lstrip("v")
            if latest:
                return {
                    "current": __version__,
                    "latest": latest,
                    "update_available": is_newer(latest),
                    "release_url": f"https://pypi.org/project/opendl-cli/{latest}/",
                    "source": "pypi",
                    "error": None,
                }
        except Exception as exc:
            errors.append(f"PyPI: {exc}")

    gh_url = custom_release_api or DEFAULT_RELEASE_API
    try:
        payload = _fetch_json(gh_url, accept="application/vnd.github+json", timeout=timeout)
        latest_gh, html_url, is_pre = _parse_github_releases_payload(payload)
        if not latest_gh:
            return {
                "current": __version__,
                "latest": None,
                "update_available": False,
                "release_url": None,
                "source": "github",
                "error": None,
                "message": "No published OpenDL release found yet.",
            }
        return {
            "current": __version__,
            "latest": latest_gh,
            "update_available": is_newer(latest_gh),
            "release_url": html_url,
            "prerelease": is_pre,
            "source": "github",
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "current": __version__,
                "latest": None,
                "update_available": False,
                "release_url": None,
                "source": "github",
                "error": None,
                "message": "No published OpenDL release found yet.",
            }
        errors.append(f"GitHub: {exc}")
    except Exception as exc:
        errors.append(f"GitHub: {exc}")

    return {
        "current": __version__,
        "latest": None,
        "update_available": False,
        "release_url": None,
        "source": "none",
        "error": "; ".join(errors) or "update check failed",
    }


def _update_cache_path(state_dir: Optional[str] = None) -> str:
    base = os.path.abspath(state_dir or default_state_dir())
    return os.path.join(base, "update_state.json")


def read_update_cache(state_dir: Optional[str] = None) -> dict[str, Any]:
    path = _update_cache_path(state_dir)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_update_cache(result: dict[str, Any], *, state_dir: Optional[str] = None) -> None:
    path = _update_cache_path(state_dir)
    payload = {
        "checked_at": time.time(),
        "current": result.get("current", __version__),
        "latest": result.get("latest"),
        "update_available": bool(result.get("update_available")),
        "release_url": result.get("release_url"),
    }
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
    except OSError:
        pass


def maybe_check_update_daily(
    *,
    state_dir: Optional[str] = None,
    interval_seconds: int = DEFAULT_CHECK_INTERVAL_SECONDS,
    timeout: float = 3.0,
) -> Optional[dict[str, Any]]:
    """Run at most one anonymous update check per day and cache the result."""
    if update_checks_disabled():
        return None
    cached = read_update_cache(state_dir)
    last = cached.get("checked_at")
    if isinstance(last, (int, float)) and (time.time() - float(last)) < interval_seconds:
        if cached.get("update_available") and cached.get("latest") and is_newer(str(cached["latest"])):
            return cached
        return None
    res = check_for_update(timeout=timeout)
    if res.get("error") is None:
        write_update_cache(res, state_dir=state_dir)
    return res if res.get("update_available") else None


def _run_upgrade_cmd(cmd: list[str], timeout: float = 300.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)


def _upgrade_argv(env: dict[str, Any], target_version: Optional[str] = None) -> Optional[list[str]]:
    pkg = f"opendl-cli=={target_version}" if target_version else "opendl-cli"
    method = env["method"]
    if method == "pipx":
        return ["pipx", "install", "--force", pkg] if target_version else ["pipx", "upgrade", "opendl-cli"]
    if method == "uv":
        return ["uv", "tool", "install", "--force", pkg] if target_version else ["uv", "tool", "upgrade", "opendl-cli"]
    if method == "venv":
        return [sys.executable, "-m", "pip", "install", "--upgrade", pkg]
    if method == "system" and env.get("can_pip_install"):
        return [sys.executable, "-m", "pip", "install", "--user", "--upgrade", pkg]
    return None


def _installed_version_check() -> Optional[str]:
    try:
        proc = subprocess.run(
            [sys.executable, "-c", "import opendl; print(opendl.__version__)"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except Exception:
        return None
    return None


def apply_update(
    *,
    db_path: Optional[str] = None,
    target_version: Optional[str] = None,
    env: Optional[dict[str, Any]] = None,
    active_downloads_count: Optional[int] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely upgrade OpenDL with active-download guard, daemon restart, and rollback."""
    from ..web.daemon import discover_running_daemon
    from ..web.native_host import _spawn_background_daemon
    from ..web.remote import RemoteMgr

    info = env or detect_install_env()
    cmd = _upgrade_argv(info, target_version=target_version)
    if cmd is None:
        return {
            "ok": False,
            "skipped": True,
            "error": format_user_error(
                f"Cannot automatically upgrade an {info['method']!r} OpenDL installation.",
                "Direct self-upgrade is only safe for pipx, uv tool, venv, or writable user pip installs.",
                info["upgrade_cmd"],
            ),
        }

    live = discover_running_daemon(db_path) if db_path else None
    if active_downloads_count is None and live:
        try:
            st = RemoteMgr(str(live["url"]), token=live.get("token")).stats()
            active_downloads_count = int(st.get("active") or 0)
        except Exception:
            active_downloads_count = 0
    if (active_downloads_count or 0) > 0:
        return {
            "ok": False,
            "deferred": True,
            "error": format_user_error(
                "Update deferred because downloads are currently active.",
                f"{active_downloads_count} download(s) are in progress; restarting the daemon now would interrupt them.",
                "Wait for downloads to finish (or pause them), then run `opendl update --install`.",
            ),
        }

    if dry_run:
        return {"ok": True, "dry_run": True, "previous_version": __version__, "command": cmd, "restart_daemon": bool(live)}

    prev_version = __version__
    if live and db_path:
        try:
            RemoteMgr(str(live["url"]), token=live.get("token"))._post("/api/stop", {})
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and discover_running_daemon(db_path):
                time.sleep(0.1)
        except Exception:
            pass

    proc = _run_upgrade_cmd(cmd)
    new_ver = _installed_version_check() if proc.returncode == 0 else None
    if proc.returncode != 0 or not new_ver:
        rollback_cmd = _upgrade_argv(info, target_version=prev_version)
        rolled_back = False
        if rollback_cmd is not None:
            rb = _run_upgrade_cmd(rollback_cmd)
            rolled_back = rb.returncode == 0
        if live and db_path:
            try:
                _spawn_background_daemon(db_path)
            except Exception:
                pass
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or ["upgrade command failed"])[-1]
        return {
            "ok": False,
            "previous_version": prev_version,
            "rolled_back": rolled_back,
            "error": format_user_error(
                f"OpenDL update failed (kept/restored {prev_version}: {'yes' if rolled_back else 'check manually'}).",
                detail,
                info["upgrade_cmd"],
            ),
        }

    restarted = False
    if live and db_path:
        try:
            _spawn_background_daemon(db_path)
            restarted = True
        except Exception:
            restarted = False

    return {
        "ok": True,
        "previous_version": prev_version,
        "version": new_ver,
        "command": cmd,
        "restarted_daemon": restarted,
    }


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(paths: list[str], output: str) -> str:
    lines = [f"{sha256_file(path)}  {os.path.basename(path)}" for path in paths]
    with open(output, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return output


def verify_checksums(checksum_file: str, directory: str | None = None) -> dict[str, Any]:
    base = directory or os.path.dirname(os.path.abspath(checksum_file))
    results = []
    with open(checksum_file, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            expected, _, name = line.partition("  ")
            name = name.strip().lstrip("*")
            path = os.path.join(base, name)
            actual = sha256_file(path) if os.path.exists(path) else None
            results.append({"file": name, "ok": actual == expected.lower(), "expected": expected.lower(), "actual": actual})
    return {"ok": bool(results) and all(r["ok"] for r in results), "files": results}
