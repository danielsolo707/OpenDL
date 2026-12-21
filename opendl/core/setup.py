"""Interactive and non-interactive setup wizard and environment detection."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .. import __version__
from .autostart import disable_autostart, enable_autostart
from .errors import format_user_error
from .manager import default_download_dir, default_state_dir
from .store import Store

VALID_UPDATE_POLICIES = ("notify", "auto", "off")


def _is_editable_source_checkout() -> bool:
    pkg_root = Path(__file__).resolve().parents[2]
    return (pkg_root / "pyproject.toml").is_file() and (pkg_root / ".git").exists()


def _is_externally_managed_python() -> bool:
    """Detect PEP 668 externally-managed system Python installations."""
    if sys.prefix != sys.base_prefix:
        return False
    for key in ("stdlib", "platstdlib"):
        d = sysconfig.get_path(key)
        if d and os.path.isfile(os.path.join(d, "EXTERNALLY-MANAGED")):
            return True
    return False


def detect_install_env() -> dict[str, Any]:
    """Classify how OpenDL is installed so setup/update/uninstall give accurate commands."""
    frozen = bool(getattr(sys, "frozen", False))
    prefix = os.path.abspath(sys.prefix)
    prefix_norm = prefix.replace("\\", "/").lower()
    in_venv = sys.prefix != sys.base_prefix
    editable = (not frozen) and _is_editable_source_checkout()
    pep668 = (not frozen) and _is_externally_managed_python()

    if frozen:
        method = "frozen"
        can_pip = False
        install_cmd = 'pipx install "opendl-cli[all]"'
        upgrade_cmd = "Download the latest portable zip from https://github.com/danielsolo707/OpenDL/releases"
        uninstall_cmd = "Delete the portable OpenDL folder after running `opendl uninstall`."
    elif editable:
        method = "editable"
        can_pip = True
        install_cmd = f'"{sys.executable}" -m pip install -e ".[all]"'
        upgrade_cmd = "git pull && " + f'"{sys.executable}" -m pip install -e ".[all]"'
        uninstall_cmd = f'"{sys.executable}" -m pip uninstall opendl-cli'
    elif "/pipx/venvs/" in prefix_norm:
        method = "pipx"
        can_pip = False
        install_cmd = 'pipx install --force "opendl-cli[all]"'
        upgrade_cmd = "pipx upgrade opendl-cli"
        uninstall_cmd = "pipx uninstall opendl-cli"
    elif "/uv/tools/" in prefix_norm:
        method = "uv"
        can_pip = False
        install_cmd = 'uv tool install --force "opendl-cli[all]"'
        upgrade_cmd = "uv tool upgrade opendl-cli"
        uninstall_cmd = "uv tool uninstall opendl-cli"
    elif in_venv:
        method = "venv"
        can_pip = True
        install_cmd = f'"{sys.executable}" -m pip install "opendl-cli[all]"'
        upgrade_cmd = f'"{sys.executable}" -m pip install --upgrade opendl-cli'
        uninstall_cmd = f'"{sys.executable}" -m pip uninstall opendl-cli'
    else:
        method = "system"
        can_pip = not pep668
        if pep668:
            install_cmd = 'pipx install "opendl-cli[all]"'
            upgrade_cmd = "pipx upgrade opendl-cli"
            uninstall_cmd = "pipx uninstall opendl-cli"
        else:
            install_cmd = f'"{sys.executable}" -m pip install --user "opendl-cli[all]"'
            upgrade_cmd = f'"{sys.executable}" -m pip install --user --upgrade opendl-cli'
            uninstall_cmd = f'"{sys.executable}" -m pip uninstall opendl-cli'

    return {
        "method": method,
        "frozen": frozen,
        "editable": editable,
        "in_venv": in_venv,
        "pep668": pep668,
        "python": sys.executable,
        "can_pip_install": can_pip,
        "install_cmd": install_cmd,
        "upgrade_cmd": upgrade_cmd,
        "uninstall_cmd": uninstall_cmd,
    }


def missing_optional_extras() -> list[str]:
    """Return missing optional extra feature names (dashboard is always built into base)."""
    missing: list[str] = []
    if importlib.util.find_spec("rich") is None:
        missing.append("tui (Rich TUI)")
    if importlib.util.find_spec("fastmcp") is None:
        missing.append("mcp (AI agent MCP server)")
    if importlib.util.find_spec("yt_dlp") is None and shutil.which("yt-dlp") is None:
        missing.append("ytdlp (video/audio extraction)")
    return missing


def install_extras(
    *,
    env: Optional[dict[str, Any]] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install `opendl-cli[all]` when safe, or return the exact copyable command."""
    info = env or detect_install_env()
    if info["method"] == "frozen":
        return {
            "ok": False,
            "skipped": True,
            "reason": "Portable binary builds cannot run pip inside the executable.",
            "next_step": info["install_cmd"],
        }
    if not info["can_pip_install"]:
        if info["method"] == "pipx":
            why = "OpenDL is managed by pipx, so running pip directly would be overwritten on the next pipx upgrade."
        elif info["method"] == "uv":
            why = "OpenDL is managed by uv tools, so uv should install the extras cleanly."
        elif info["pep668"]:
            why = "This Python is externally managed (PEP 668) and blocks direct pip installs."
        else:
            why = f"Automatic pip install is not supported for install method {info['method']!r}."
        return {
            "ok": False,
            "skipped": True,
            "reason": why,
            "next_step": info["install_cmd"],
        }

    if info["method"] == "editable":
        pkg_root = str(Path(__file__).resolve().parents[2])
        cmd = [sys.executable, "-m", "pip", "install", "-e", f"{pkg_root}[all]"]
    elif info["method"] == "venv":
        cmd = [sys.executable, "-m", "pip", "install", "opendl-cli[all]"]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--user", "opendl-cli[all]"]

    if dry_run:
        return {"ok": True, "dry_run": True, "command": cmd}

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "error": format_user_error(
                "Could not install OpenDL optional extras.",
                str(exc),
                info["install_cmd"],
            ),
        }
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        reason = tail[-1] if tail else f"pip exited with code {proc.returncode}"
        return {
            "ok": False,
            "error": format_user_error(
                "Could not install OpenDL optional extras.",
                reason,
                info["install_cmd"],
            ),
        }
    return {"ok": True, "command": cmd}


def mcp_client_snippet(download_dir: str) -> str:
    """Return a ready-to-copy MCP server JSON snippet."""
    return json.dumps(
        {
            "mcpServers": {
                "opendl": {
                    "command": "opendl-mcp",
                    "args": ["--root", download_dir, "--protocol", "legacy"],
                }
            }
        },
        indent=2,
    )


def _prompt_yes_no(
    prompt: str,
    *,
    default: bool,
    interactive: bool,
    input_fn: Callable[[str], str],
) -> bool:
    if not interactive:
        return default
    suffix = " [Y/n]: " if default else " [y/N]: "
    try:
        raw = input_fn(prompt + suffix).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    if not raw:
        return default
    return raw in ("y", "yes", "1", "true")


def _prompt_text(
    prompt: str,
    *,
    default: str,
    interactive: bool,
    input_fn: Callable[[str], str],
) -> str:
    if not interactive:
        return default
    try:
        raw = input_fn(f"{prompt} [{default}]: ").strip()
    except (EOFError, KeyboardInterrupt):
        return default
    return raw or default


def _prompt_choice(
    prompt: str,
    *,
    choices: tuple[str, ...],
    default: str,
    interactive: bool,
    input_fn: Callable[[str], str],
) -> str:
    if not interactive:
        return default
    opts = "/".join(choices)
    try:
        raw = input_fn(f"{prompt} ({opts}) [{default}]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return default
    if raw in choices:
        return raw
    return default


def run_setup(
    *,
    db_path: str,
    state_dir: Optional[str] = None,
    chrome_extension_ids: Optional[list[str]] = None,
    assume_yes: bool = False,
    reset: bool = False,
    input_fn: Callable[[str], str] = input,
    printer: Callable[[str], None] = print,
    install_fn: Optional[Callable[[], dict[str, Any]]] = None,
    autostart_enable_fn: Optional[Callable[..., dict[str, Any]]] = None,
    autostart_disable_fn: Optional[Callable[..., dict[str, Any]]] = None,
    browser_install_fn: Optional[Callable[..., dict[str, Any]]] = None,
    tty_override: Optional[bool] = None,
    skip_browser_register: bool = False,
    skip_extras_install: bool = False,
) -> dict[str, Any]:
    """Run interactive or non-interactive OpenDL setup and persist choices in SQLite."""
    from ..web.native_host import DEFAULT_CHROME_EXTENSION_ID, install_all_browsers

    is_tty = bool(sys.stdin.isatty()) if tty_override is None else bool(tty_override)
    interactive = (not assume_yes) and is_tty
    eff_state_dir = os.path.abspath(state_dir or default_state_dir())
    store = Store(db_path)
    try:
        cur_autostart = False if reset else bool(store.get_setting("autostart_enabled", False))
        cur_dl = default_download_dir() if reset else str(store.get_setting("download_dir", None) or default_download_dir())
        cur_update = "notify" if reset else str(store.get_setting("update_policy", "notify") or "notify")
        if cur_update not in VALID_UPDATE_POLICIES:
            cur_update = "notify"

        if interactive:
            printer("OpenDL setup — press Enter to accept each default.")

        # 1. Autostart (default: off)
        want_autostart = _prompt_yes_no(
            "1. Start OpenDL automatically when your system starts?",
            default=cur_autostart if not reset else False,
            interactive=interactive,
            input_fn=input_fn,
        )

        # 2. Optional extras (default: yes; Web Dashboard is already in the base install)
        env = detect_install_env()
        missing = missing_optional_extras()
        extras_result: dict[str, Any] = {
            "ok": True,
            "skipped": True,
            "reason": "Skipped.",
            "next_step": env["install_cmd"],
            "missing_before": missing,
        }
        if missing and not skip_extras_install:
            summary_missing = ", ".join(missing)
            if interactive:
                printer(f"   Note: the Web Dashboard is already included. Missing optional extras: {summary_missing}.")
            want_extras = _prompt_yes_no(
                "2. Install optional extras (Rich TUI, MCP server for AI agents, yt-dlp)?",
                default=True,
                interactive=interactive,
                input_fn=input_fn,
            )
            if not want_extras:
                extras_result = {
                    "ok": True,
                    "skipped": True,
                    "declined": True,
                    "reason": "You chose not to install them.",
                    "next_step": env["install_cmd"],
                    "missing_before": missing,
                }
            elif want_extras:
                if interactive:
                    installer = install_fn or (lambda: install_extras(env=env))
                    extras_result = installer()
                else:
                    # Non-interactive / CI / --yes never silently installs packages over the network.
                    extras_result = {
                        "ok": False,
                        "skipped": True,
                        "reason": "Skipped automatic package install in non-interactive mode (no silent installs).",
                        "next_step": env["install_cmd"],
                        "missing_before": missing,
                    }
        elif not missing:
            extras_result = {"ok": True, "already_installed": True, "missing_before": []}

        # 3. Default download folder (default: OS Downloads folder)
        chosen_dl = os.path.abspath(
            os.path.expanduser(
                _prompt_text(
                    "3. Where should files be downloaded?",
                    default=cur_dl,
                    interactive=interactive,
                    input_fn=input_fn,
                )
            )
        )
        os.makedirs(chosen_dl, exist_ok=True)

        # 4. Update policy (default: notify only — never silent updates)
        update_policy = _prompt_choice(
            "4. Update preference (notify = check daily & alert, auto = update when idle, off = manual)",
            choices=VALID_UPDATE_POLICIES,
            default=cur_update if not reset else "notify",
            interactive=interactive,
            input_fn=input_fn,
        )

        # Apply autostart choice
        en_fn = autostart_enable_fn or enable_autostart
        dis_fn = autostart_disable_fn or disable_autostart
        if want_autostart:
            autostart_res = en_fn(state_dir=eff_state_dir)
        else:
            autostart_res = dis_fn(state_dir=eff_state_dir)
        autostart_effective = bool(want_autostart and autostart_res.get("ok", False))

        # Configure browser extension Native Messaging manifests
        browser_res: dict[str, Any] = {"ok": True, "installed": {}, "errors": {}, "skipped": skip_browser_register}
        if not skip_browser_register:
            extra_chrome = [DEFAULT_CHROME_EXTENSION_ID] + [
                e for e in (chrome_extension_ids or []) if e and e != DEFAULT_CHROME_EXTENSION_ID
            ]
            b_fn = browser_install_fn or install_all_browsers
            browser_res = b_fn(state_dir=eff_state_dir, chrome_extension_ids=extra_chrome)

        # Persist user choices for `doctor` and runtime
        store.set_setting("download_dir", chosen_dl)
        store.set_setting("autostart_enabled", autostart_effective)
        store.set_setting("update_policy", update_policy)
        store.set_setting("setup_completed_at", time.time())
        store.set_setting("setup_version", __version__)

        return {
            "ok": bool(
                (not want_autostart or autostart_res.get("ok", False))
                and (skip_browser_register or bool(browser_res.get("installed")))
            ),
            "interactive": interactive,
            "download_dir": chosen_dl,
            "autostart_enabled": autostart_effective,
            "autostart": autostart_res,
            "update_policy": update_policy,
            "extras": extras_result,
            "install_env": env,
            "browsers": browser_res,
            "mcp_config": mcp_client_snippet(chosen_dl),
        }
    finally:
        store.close()
