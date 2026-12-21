"""Cross-platform OS autostart manager for the OpenDL loopback daemon (port 1700).

Unlike `opendl service` (which generates templates for the remote/HTTP MCP server
on port 8000), this module manages the optional always-on local daemon using
official per-OS mechanisms:
- Linux:   systemd user unit (`systemctl --user enable`, no root)
- macOS:   LaunchAgent plist in `~/Library/LaunchAgents`
- Windows: Task Scheduler logon task (XML with auto-restart and battery-safe flags)

No secrets are ever embedded in service definitions: the daemon reads its bearer
token from `opendl.token` inside the per-user state directory.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Optional
from xml.sax.saxutils import escape as xml_escape

from .errors import format_user_error
from .manager import default_state_dir

DEFAULT_AUTOSTART_NAME = "opendl-daemon"
DEFAULT_WINDOWS_TASK_NAME = "OpenDL Daemon"
DEFAULT_MACOS_LABEL = "com.opendl.daemon"
DEFAULT_DAEMON_HOST = "127.0.0.1"
DEFAULT_DAEMON_PORT = 1700


def _validate_name(name: str) -> str:
    clean = (name or DEFAULT_AUTOSTART_NAME).strip()
    if not clean or not re.fullmatch(r"[A-Za-z0-9._-]+", clean):
        raise ValueError(f"invalid autostart service name: {name!r}")
    return clean


def _daemon_command(host: str = DEFAULT_DAEMON_HOST, port: int = DEFAULT_DAEMON_PORT) -> list[str]:
    """Return argv to start the headless loopback daemon without a console window."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(
            format_user_error(
                f"Refusing to configure autostart on non-loopback host {host!r}.",
                "Autostart is restricted to loopback addresses for security.",
                "Use `127.0.0.1` (default) or run `opendl server start --host ... --cert ... --key ... --allow-remote` manually.",
            )
        )
    if getattr(sys, "frozen", False):
        return [sys.executable, "server", "start", "--host", host, "--port", str(int(port))]
    py_exe = sys.executable
    if os.name == "nt":
        pyw = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "pythonw.exe")
        if os.path.isfile(pyw):
            py_exe = pyw
    return [py_exe, "-m", "opendl", "server", "start", "--host", host, "--port", str(int(port))]


def _systemd_unit_path(name: str) -> str:
    base = os.environ.get("OPENDL_AUTOSTART_DIR", "").strip()
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".config", "systemd", "user")
    return os.path.join(base, f"{name}.service")


def _launchd_plist_path(label: str = DEFAULT_MACOS_LABEL) -> str:
    base = os.environ.get("OPENDL_AUTOSTART_DIR", "").strip()
    if not base:
        base = os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")
    return os.path.join(base, f"{label}.plist")


def _windows_xml_path(state_dir: Optional[str] = None) -> str:
    base = os.environ.get("OPENDL_AUTOSTART_DIR", "").strip()
    if not base:
        base = os.path.abspath(state_dir or default_state_dir())
    return os.path.join(base, "autostart-task.xml")


def _render_systemd_unit(cmd: list[str], log_path: str) -> str:
    exec_start = " ".join(shlex.quote(part) for part in cmd)
    return "\n".join([
        "[Unit]",
        "Description=OpenDL local loopback download daemon",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={exec_start}",
        "Restart=on-failure",
        "RestartSec=5",
        f"StandardOutput=append:{log_path}",
        f"StandardError=append:{log_path}",
        "Environment=PYTHONUNBUFFERED=1",
        "Environment=OPENDL_NO_BROWSER=1",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def _render_launchd_plist(cmd: list[str], log_path: str, label: str = DEFAULT_MACOS_LABEL) -> str:
    args_xml = "\n".join(f"    <string>{xml_escape(part)}</string>" for part in cmd)
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
        '<plist version="1.0">',
        "<dict>",
        "  <key>Label</key>",
        f"  <string>{xml_escape(label)}</string>",
        "  <key>ProgramArguments</key>",
        "  <array>",
        args_xml,
        "  </array>",
        "  <key>RunAtLoad</key>",
        "  <true/>",
        "  <key>KeepAlive</key>",
        "  <dict>",
        "    <key>SuccessfulExit</key>",
        "    <false/>",
        "  </dict>",
        "  <key>ProcessType</key>",
        "  <string>Background</string>",
        "  <key>StandardOutPath</key>",
        f"  <string>{xml_escape(log_path)}</string>",
        "  <key>StandardErrorPath</key>",
        f"  <string>{xml_escape(log_path)}</string>",
        "  <key>EnvironmentVariables</key>",
        "  <dict>",
        "    <key>OPENDL_NO_BROWSER</key>",
        "    <string>1</string>",
        "  </dict>",
        "</dict>",
        "</plist>",
        "",
    ])


def _render_windows_task_xml(cmd: list[str]) -> str:
    exe = xml_escape(cmd[0])
    args = xml_escape(subprocess.list2cmdline(cmd[1:])) if len(cmd) > 1 else ""
    return "\n".join([
        '<?xml version="1.0" encoding="UTF-16"?>',
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
        "  <RegistrationInfo>",
        "    <Description>OpenDL local loopback download daemon (127.0.0.1 only, no secrets embedded).</Description>",
        "  </RegistrationInfo>",
        "  <Triggers>",
        "    <LogonTrigger>",
        "      <Enabled>true</Enabled>",
        "    </LogonTrigger>",
        "  </Triggers>",
        "  <Settings>",
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>",
        "    <AllowHardTerminate>true</AllowHardTerminate>",
        "    <StartWhenAvailable>true</StartWhenAvailable>",
        "    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>",
        "    <AllowStartOnDemand>true</AllowStartOnDemand>",
        "    <Enabled>true</Enabled>",
        "    <Hidden>true</Hidden>",
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>",
        "    <RestartOnFailure>",
        "      <Interval>PT1M</Interval>",
        "      <Count>3</Count>",
        "    </RestartOnFailure>",
        "  </Settings>",
        "  <Actions Context=\"Author\">",
        "    <Exec>",
        f"      <Command>{exe}</Command>",
        f"      <Arguments>{args}</Arguments>",
        "    </Exec>",
        "  </Actions>",
        "</Task>",
        "",
    ])


def _run_quiet(argv: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(argv, **kwargs)


def autostart_status(
    *,
    name: str = DEFAULT_AUTOSTART_NAME,
    state_dir: Optional[str] = None,
) -> dict[str, Any]:
    """Inspect current OS autostart status without changing anything."""
    clean_name = _validate_name(name)
    if os.name == "nt":
        xml_path = _windows_xml_path(state_dir)
        registered = False
        detail = "Task Scheduler logon task is not registered."
        if shutil.which("schtasks"):
            proc = _run_quiet(["schtasks", "/Query", "/TN", DEFAULT_WINDOWS_TASK_NAME])
            registered = proc.returncode == 0
            if registered:
                detail = f"Windows Task Scheduler task '{DEFAULT_WINDOWS_TASK_NAME}' is enabled."
        return {
            "platform": "windows",
            "mechanism": "task_scheduler",
            "name": DEFAULT_WINDOWS_TASK_NAME,
            "enabled": registered,
            "definition_path": xml_path if os.path.isfile(xml_path) else None,
            "detail": detail,
        }
    if sys.platform == "darwin":
        plist = _launchd_plist_path(DEFAULT_MACOS_LABEL)
        exists = os.path.isfile(plist)
        return {
            "platform": "macos",
            "mechanism": "launch_agent",
            "name": DEFAULT_MACOS_LABEL,
            "enabled": exists,
            "definition_path": plist if exists else None,
            "detail": f"LaunchAgent present at {plist}." if exists else "LaunchAgent is not installed.",
        }
    unit = _systemd_unit_path(clean_name)
    exists = os.path.isfile(unit)
    enabled = exists
    detail = f"systemd user unit present at {unit}." if exists else "systemd user unit is not installed."
    if exists and shutil.which("systemctl"):
        proc = _run_quiet(["systemctl", "--user", "is-enabled", f"{clean_name}.service"])
        state = (proc.stdout or "").strip()
        if state:
            enabled = state in ("enabled", "static", "linked")
            detail = f"systemd user unit {clean_name}.service is {state}."
    return {
        "platform": "linux",
        "mechanism": "systemd_user",
        "name": clean_name,
        "enabled": enabled,
        "definition_path": unit if exists else None,
        "detail": detail,
    }


def enable_autostart(
    *,
    name: str = DEFAULT_AUTOSTART_NAME,
    host: str = DEFAULT_DAEMON_HOST,
    port: int = DEFAULT_DAEMON_PORT,
    state_dir: Optional[str] = None,
    dry_run: bool = False,
    run_now: bool = False,
) -> dict[str, Any]:
    """Install and enable the OS-native loopback daemon autostart entry."""
    clean_name = _validate_name(name)
    base_dir = os.path.abspath(state_dir or default_state_dir())
    os.makedirs(base_dir, exist_ok=True)
    log_path = os.path.join(base_dir, "daemon.log")
    cmd = _daemon_command(host=host, port=port)

    if os.name == "nt":
        xml_path = _windows_xml_path(base_dir)
        content = _render_windows_task_xml(cmd)
        result: dict[str, Any] = {
            "ok": True,
            "dry_run": dry_run,
            "platform": "windows",
            "mechanism": "task_scheduler",
            "name": DEFAULT_WINDOWS_TASK_NAME,
            "definition_path": xml_path,
            "command": cmd,
            "host": host,
            "port": int(port),
            "preview": content,
        }
        if dry_run:
            return result
        with open(xml_path, "w", encoding="utf-16") as f:
            f.write(content)
        if not shutil.which("schtasks"):
            result["ok"] = False
            result["error"] = format_user_error(
                "Could not register Windows autostart task.",
                "`schtasks` was not found on PATH.",
                f"Import {xml_path} manually in Task Scheduler.",
            )
            return result
        proc = _run_quiet(["schtasks", "/Create", "/TN", DEFAULT_WINDOWS_TASK_NAME, "/XML", xml_path, "/F"])
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            result["ok"] = False
            result["error"] = format_user_error(
                "Could not register Windows autostart task.",
                err or f"schtasks exited with code {proc.returncode}.",
                "Try running `opendl autostart enable` in a normal user terminal, or disable antivirus prompts blocking schtasks.",
            )
            return result
        if run_now:
            _run_quiet(["schtasks", "/Run", "/TN", DEFAULT_WINDOWS_TASK_NAME])
        return result

    if sys.platform == "darwin":
        plist_path = _launchd_plist_path(DEFAULT_MACOS_LABEL)
        content = _render_launchd_plist(cmd, log_path, DEFAULT_MACOS_LABEL)
        result = {
            "ok": True,
            "dry_run": dry_run,
            "platform": "macos",
            "mechanism": "launch_agent",
            "name": DEFAULT_MACOS_LABEL,
            "definition_path": plist_path,
            "command": cmd,
            "host": host,
            "port": int(port),
            "preview": content,
        }
        if dry_run:
            return result
        os.makedirs(os.path.dirname(plist_path), exist_ok=True)
        with open(plist_path, "w", encoding="utf-8") as f:
            f.write(content)
        if shutil.which("launchctl"):
            domain = f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/501"
            _run_quiet(["launchctl", "bootout", domain, plist_path])
            proc = _run_quiet(["launchctl", "bootstrap", domain, plist_path])
            if proc.returncode != 0:
                # Fallback for older macOS launchctl versions
                proc = _run_quiet(["launchctl", "load", "-w", plist_path])
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                result["ok"] = False
                result["error"] = format_user_error(
                    "LaunchAgent file was written, but launchctl could not load it.",
                    err or f"launchctl exited with code {proc.returncode}.",
                    f"Run `launchctl load -w {shlex.quote(plist_path)}` after logging in.",
                )
        return result

    unit_path = _systemd_unit_path(clean_name)
    content = _render_systemd_unit(cmd, log_path)
    result = {
        "ok": True,
        "dry_run": dry_run,
        "platform": "linux",
        "mechanism": "systemd_user",
        "name": clean_name,
        "definition_path": unit_path,
        "command": cmd,
        "host": host,
        "port": int(port),
        "preview": content,
    }
    if dry_run:
        return result
    os.makedirs(os.path.dirname(unit_path), exist_ok=True)
    with open(unit_path, "w", encoding="utf-8") as f:
        f.write(content)
    if shutil.which("systemctl"):
        _run_quiet(["systemctl", "--user", "daemon-reload"])
        args = ["systemctl", "--user", "enable"]
        if run_now:
            args.append("--now")
        args.append(f"{clean_name}.service")
        proc = _run_quiet(args)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            result["ok"] = False
            result["error"] = format_user_error(
                "systemd user unit was written, but enabling it failed.",
                err or f"systemctl exited with code {proc.returncode}.",
                f"Run `systemctl --user daemon-reload && systemctl --user enable --now {clean_name}.service` in your login session.",
            )
    return result


def disable_autostart(
    *,
    name: str = DEFAULT_AUTOSTART_NAME,
    state_dir: Optional[str] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Disable and remove any OS-native autostart entry created by OpenDL."""
    clean_name = _validate_name(name)
    removed: list[str] = []
    errors: list[str] = []

    if os.name == "nt":
        xml_path = _windows_xml_path(state_dir)
        if shutil.which("schtasks"):
            q = _run_quiet(["schtasks", "/Query", "/TN", DEFAULT_WINDOWS_TASK_NAME])
            if q.returncode == 0:
                removed.append(f"Task Scheduler:{DEFAULT_WINDOWS_TASK_NAME}")
                if not dry_run:
                    d = _run_quiet(["schtasks", "/Delete", "/TN", DEFAULT_WINDOWS_TASK_NAME, "/F"])
                    if d.returncode != 0:
                        errors.append((d.stderr or d.stdout or "schtasks delete failed").strip())
        if os.path.isfile(xml_path):
            removed.append(xml_path)
            if not dry_run:
                try:
                    os.remove(xml_path)
                except OSError as exc:
                    errors.append(str(exc))
        return {
            "ok": not errors,
            "dry_run": dry_run,
            "platform": "windows",
            "removed": removed,
            "errors": errors,
        }

    if sys.platform == "darwin":
        plist_path = _launchd_plist_path(DEFAULT_MACOS_LABEL)
        if os.path.isfile(plist_path):
            removed.append(plist_path)
            if not dry_run:
                if shutil.which("launchctl"):
                    domain = f"gui/{os.getuid()}" if hasattr(os, "getuid") else "gui/501"
                    _run_quiet(["launchctl", "bootout", domain, plist_path])
                    _run_quiet(["launchctl", "unload", "-w", plist_path])
                try:
                    os.remove(plist_path)
                except OSError as exc:
                    errors.append(str(exc))
        return {
            "ok": not errors,
            "dry_run": dry_run,
            "platform": "macos",
            "removed": removed,
            "errors": errors,
        }

    unit_path = _systemd_unit_path(clean_name)
    if os.path.isfile(unit_path):
        removed.append(unit_path)
        if not dry_run:
            if shutil.which("systemctl"):
                _run_quiet(["systemctl", "--user", "disable", "--now", f"{clean_name}.service"])
            try:
                os.remove(unit_path)
            except OSError as exc:
                errors.append(str(exc))
            if shutil.which("systemctl"):
                _run_quiet(["systemctl", "--user", "daemon-reload"])
    return {
        "ok": not errors,
        "dry_run": dry_run,
        "platform": "linux",
        "removed": removed,
        "errors": errors,
    }
