"""Clean uninstall helper for OpenDL.

Python packaging (`pip uninstall` / `pipx uninstall`) does not execute uninstall
hooks, so `opendl uninstall` removes the OS autostart service, stops any running
daemon, removes browser native-messaging manifests, and optionally removes local
state files before printing the final package-removal command.
"""
from __future__ import annotations

import os
import shutil
import time
from typing import Any, Optional

from .autostart import disable_autostart
from .manager import default_state_dir
from .setup import detect_install_env


def _stop_running_daemon(db_path: str, *, dry_run: bool = False) -> dict[str, Any]:
    from ..web.daemon import discover_running_daemon
    from ..web.remote import RemoteMgr

    live = discover_running_daemon(db_path)
    if not live:
        return {"running": False, "stopped": False}
    info: dict[str, Any] = {
        "running": True,
        "pid": live.get("pid"),
        "url": live.get("url"),
        "stopped": False,
    }
    if dry_run:
        info["planned"] = True
        return info
    try:
        RemoteMgr(str(live["url"]), token=live.get("token"))._post("/api/stop", {})
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not discover_running_daemon(db_path):
                info["stopped"] = True
                break
            time.sleep(0.1)
    except Exception as exc:
        info["error"] = str(exc)
    return info


def run_uninstall(
    *,
    db_path: Optional[str] = None,
    state_dir: Optional[str] = None,
    purge_state: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove OpenDL background services, browser integration, and optionally state."""
    from ..web.native_host import remove_native_host_manifests

    eff_state_dir = os.path.abspath(state_dir or default_state_dir())
    eff_db_path = os.path.abspath(db_path or os.path.join(eff_state_dir, "opendl.db"))

    daemon_res = _stop_running_daemon(eff_db_path, dry_run=dry_run)
    autostart_res = disable_autostart(state_dir=eff_state_dir, dry_run=dry_run)
    native_res = remove_native_host_manifests(state_dir=eff_state_dir, dry_run=dry_run)

    state_res: dict[str, Any] = {"purged": False, "path": eff_state_dir, "existed": os.path.isdir(eff_state_dir)}
    if purge_state and os.path.isdir(eff_state_dir):
        if dry_run:
            state_res["planned"] = True
        else:
            try:
                shutil.rmtree(eff_state_dir)
                state_res["purged"] = True
            except OSError as exc:
                state_res["error"] = str(exc)

    env = detect_install_env()
    ok = (
        bool(autostart_res.get("ok", True))
        and bool(native_res.get("ok", True))
        and ("error" not in state_res)
    )
    return {
        "ok": ok,
        "dry_run": dry_run,
        "daemon": daemon_res,
        "autostart": autostart_res,
        "browser_integration": native_res,
        "state": state_res,
        "next_command": env["uninstall_cmd"],
        "install_method": env["method"],
    }
