"""Browser extension Native Messaging host for OpenDL (Chrome / Edge / Brave / Firefox).

Implements the standard WebExtensions 4-byte little-endian length-prefixed JSON
stdio protocol, auto-launches the local loopback daemon silently when offline,
and forwards an explicit allowlist of safe commands (`ping`, `ensure_daemon`,
`dashboard_url`, `add`, `status`, `list`, `queues`, `snapshot`, `config`,
`snail`) to the local loopback OpenDL daemon over HTTP(S) with
`Authorization: Bearer <token>`.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, BinaryIO, Optional
from urllib.parse import urlparse

from ..core.manager import default_db_path, default_state_dir
from ..core.net import is_loopback_host
from .daemon import discover_running_daemon

MAX_NATIVE_MESSAGE_BYTES = 1024 * 1024  # 1 MiB Chromium native messaging limit
NATIVE_HOST_NAME = "com.opendl.native_host"
DEFAULT_CHROME_EXTENSION_ID = "ijofdlbojjpfamclmhflephombbminbh"
DEFAULT_FIREFOX_EXTENSION_ID = "opendl@danielsolo707.github.io"
SUPPORTED_BROWSERS = ("chrome", "chromium", "edge", "brave", "firefox")
ALLOWED_COMMANDS = frozenset({
    "ping",
    "ensure_daemon",
    "dashboard_url",
    "add",
    "status",
    "list",
    "queues",
    "snapshot",
    "config",
    "snail",
})


def read_native_message(stream: BinaryIO) -> Optional[dict[str, Any]]:
    """Read one 4-byte LE length-prefixed JSON object from `stream`, or None on EOF."""
    hdr = stream.read(4)
    if not hdr:
        return None
    if len(hdr) < 4:
        raise ValueError("truncated native messaging length prefix")
    length = struct.unpack("<I", hdr)[0]
    if length == 0 or length > MAX_NATIVE_MESSAGE_BYTES:
        raise ValueError(f"invalid native messaging frame size: {length}")
    raw = stream.read(length)
    if len(raw) < length:
        raise ValueError("truncated native messaging payload")
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("native messaging payload must be a JSON object")
    return obj


def write_native_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Write one 4-byte LE length-prefixed JSON object to `stream`."""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_NATIVE_MESSAGE_BYTES:
        raw = json.dumps({"ok": False, "error": "response exceeded 1 MiB native messaging limit"}).encode("utf-8")
    stream.write(struct.pack("<I", len(raw)))
    stream.write(raw)
    stream.flush()


def _spawn_background_daemon(db_path: Optional[str] = None) -> None:
    """Best-effort launch of a detached loopback `opendl server start` daemon (no console window)."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "server", "start"]
    else:
        py_exe = sys.executable
        if os.name == "nt":
            pyw = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "pythonw.exe")
            if os.path.isfile(pyw):
                py_exe = pyw
        cmd = [py_exe, "-m", "opendl", "server", "start"]
    if db_path:
        cmd.extend(["--db", os.path.abspath(db_path)])
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        kwargs["creationflags"] = flags | no_win
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def _resolve_daemon(
    db_path: Optional[str],
    daemon_url: Optional[str],
    token: Optional[str],
    *,
    auto_start: bool = False,
) -> tuple[str, Optional[str]]:
    if daemon_url:
        u = daemon_url.rstrip("/")
        tok = token or os.environ.get("OPENDL_TOKEN") or None
        return u, tok
    target_db = db_path or default_db_path()
    live = discover_running_daemon(target_db)
    if (not live or not live.get("url")) and auto_start:
        try:
            _spawn_background_daemon(db_path)
        except Exception:
            pass
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            time.sleep(0.15)
            live = discover_running_daemon(target_db)
            if live and live.get("url"):
                break
    if not live or not live.get("url"):
        raise RuntimeError("no running OpenDL daemon found; start `opendl web` or `opendl server start`")
    return str(live["url"]).rstrip("/"), token or live.get("token")


def _daemon_call(
    base_url: str,
    token: Optional[str],
    method: str,
    path: str,
    body: Optional[dict[str, Any]] = None,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not is_loopback_host(parsed.hostname or ""):
        raise ValueError("native messaging host only connects to loopback OpenDL daemons")
    hdrs: dict[str, str] = {"Accept": "application/json"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if method.upper() == "POST":
        data = json.dumps(body if body is not None else {}).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(base_url + path, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_NATIVE_MESSAGE_BYTES)
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else {"ok": True, "data": obj}
    except urllib.error.HTTPError as exc:
        try:
            err_body = exc.read(65536).decode("utf-8", errors="replace")
            parsed_err = json.loads(err_body)
            if isinstance(parsed_err, dict):
                return parsed_err
        except Exception:
            pass
        return {"ok": False, "error": f"daemon HTTP {exc.code}"}


def handle_native_request(
    msg: dict[str, Any],
    *,
    db_path: Optional[str] = None,
    daemon_url: Optional[str] = None,
    token: Optional[str] = None,
    auto_start: bool = False,
) -> dict[str, Any]:
    """Dispatch a single validated browser-extension command to the local daemon."""
    cmd = str(msg.get("cmd") or "").strip().lower()
    if cmd not in ALLOWED_COMMANDS:
        return {"ok": False, "error": f"unsupported command: {cmd!r}"}
    try:
        should_start = auto_start or bool(msg.get("auto_start")) or cmd in ("ensure_daemon", "dashboard_url", "add")
        base_url, tok = _resolve_daemon(db_path, daemon_url, token, auto_start=should_start)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    try:
        if cmd == "ping":
            res = _daemon_call(base_url, tok, "GET", "/api/version")
            if res.get("ok"):
                res.setdefault("daemon_url", base_url)
            return res
        if cmd == "ensure_daemon":
            ver = _daemon_call(base_url, tok, "GET", "/api/version")
            if not ver.get("ok"):
                return ver
            cfg_res = _daemon_call(base_url, tok, "GET", "/api/config")
            raw_cfg = cfg_res.get("data")
            cfg_data: dict[str, Any] = raw_cfg if isinstance(raw_cfg, dict) else {}
            return {
                "ok": True,
                "version": ver.get("version"),
                "daemon_url": base_url,
                "token": tok or "",
                "download_dir": cfg_data.get("download_dir") or "",
            }
        if cmd == "dashboard_url":
            minted = _daemon_call(base_url, tok, "POST", "/api/auth/mint_pair", {})
            if minted.get("ok") and minted.get("url"):
                return {
                    "ok": True,
                    "url": minted["url"],
                    "daemon_url": base_url,
                }
            return {
                "ok": True,
                "url": base_url.rstrip("/") + "/",
                "daemon_url": base_url,
            }
        if cmd == "status":
            return _daemon_call(base_url, tok, "GET", "/api/status")
        if cmd == "list":
            return _daemon_call(base_url, tok, "GET", "/api/ls")
        if cmd == "queues":
            return _daemon_call(base_url, tok, "GET", "/api/queues")
        if cmd == "snapshot":
            return _daemon_call(base_url, tok, "GET", "/api/snapshot")
        if cmd == "config":
            return _daemon_call(base_url, tok, "GET", "/api/config")
        if cmd == "snail":
            payload: dict[str, Any] = {}
            if "enabled" in msg and msg["enabled"] is not None:
                payload["enabled"] = bool(msg["enabled"])
            return _daemon_call(base_url, tok, "POST", "/api/snail", payload)
        if cmd == "add":
            url = msg.get("url")
            urls = msg.get("urls")
            if not url and not urls:
                return {"ok": False, "error": "url or urls is required"}
            add_body: dict[str, Any] = {}
            if url:
                add_body["url"] = str(url)
            if isinstance(urls, list):
                add_body["urls"] = [str(u) for u in urls if isinstance(u, str) and u.strip()]
            for key in ("filename", "queue", "category", "on_duplicate", "backend", "dest_dir"):
                if msg.get(key) is not None and str(msg[key]).strip():
                    add_body[key] = str(msg[key])
            meta: dict[str, Any] = {"origin": "web", "actor": "browser-extension"}
            if msg.get("browser_headers", True):
                meta["browser_headers"] = True
            if msg.get("referer"):
                meta["referer"] = str(msg["referer"])
            if msg.get("cookie"):
                meta["cookie"] = str(msg["cookie"])
            if msg.get("user_agent"):
                meta["user_agent"] = str(msg["user_agent"])
            add_body["meta"] = meta
            return _daemon_call(base_url, tok, "POST", "/api/add", add_body)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": f"unhandled command: {cmd!r}"}


def run_native_host_once(
    in_stream: BinaryIO,
    out_stream: BinaryIO,
    *,
    db_path: Optional[str] = None,
    daemon_url: Optional[str] = None,
    token: Optional[str] = None,
    auto_start: bool = False,
) -> bool:
    """Process one native messaging request; returns False on EOF."""
    try:
        msg = read_native_message(in_stream)
    except Exception as exc:
        write_native_message(out_stream, {"ok": False, "error": str(exc)})
        return False
    if msg is None:
        return False
    req_id = msg.get("id")
    resp = handle_native_request(
        msg,
        db_path=db_path,
        daemon_url=daemon_url,
        token=token,
        auto_start=auto_start,
    )
    if req_id is not None and "id" not in resp:
        resp["id"] = req_id
    write_native_message(out_stream, resp)
    return True


def serve_native_host(
    *,
    db_path: Optional[str] = None,
    daemon_url: Optional[str] = None,
    token: Optional[str] = None,
    auto_start: bool = True,
) -> int:
    """Run the stdio native messaging event loop until stdin closes."""
    if sys.stdin is None or sys.stdout is None:
        return 0
    in_stream = getattr(sys.stdin, "buffer", None)
    out_stream = getattr(sys.stdout, "buffer", None)
    if in_stream is None or out_stream is None:
        return 0
    while run_native_host_once(
        in_stream,
        out_stream,
        db_path=db_path,
        daemon_url=daemon_url,
        token=token,
        auto_start=auto_start,
    ):
        pass
    return 0


def main() -> int:
    """Dedicated entrypoint (`opendl-native-host`) for browser Native Messaging."""
    return serve_native_host(auto_start=True)


def generate_native_messaging_manifest(
    browser: str = "chrome",
    *,
    extension_ids: Optional[list[str]] = None,
    executable: Optional[str] = None,
    host_name: str = NATIVE_HOST_NAME,
) -> dict[str, Any]:
    """Generate a Chromium/Edge/Brave or Firefox native messaging host manifest dict."""
    b = (browser or "chrome").strip().lower()
    if b not in SUPPORTED_BROWSERS:
        raise ValueError(
            f"unsupported browser: {browser!r} (expected one of {', '.join(SUPPORTED_BROWSERS)})"
        )
    if extension_ids is None:
        clean_ids = [DEFAULT_FIREFOX_EXTENSION_ID if b == "firefox" else DEFAULT_CHROME_EXTENSION_ID]
    else:
        clean_ids = [str(eid).strip() for eid in extension_ids if str(eid).strip()]
    if not clean_ids:
        raise ValueError("at least one extension_id is required")
    exe = executable or os.path.abspath(sys.argv[0] or "opendl")
    manifest: dict[str, Any] = {
        "name": host_name,
        "description": "OpenDL Native Messaging Host",
        "path": exe,
        "type": "stdio",
    }
    if b == "firefox":
        manifest["allowed_extensions"] = clean_ids
    else:
        manifest["allowed_origins"] = [
            eid if eid.startswith("chrome-extension://") else f"chrome-extension://{eid}/"
            for eid in clean_ids
        ]
    return manifest


def _resolve_launcher_path(nm_dir: str, host_name: str) -> str:
    """Return a console-free executable or wrapper script path for Native Messaging."""
    if not getattr(sys, "frozen", False):
        scripts_dir = os.path.dirname(os.path.abspath(sys.executable))
        cand_name = "opendl-native-host.exe" if os.name == "nt" else "opendl-native-host"
        direct_bin = os.path.join(scripts_dir, cand_name)
        if os.path.isfile(direct_bin):
            return direct_bin
        on_path = shutil.which(cand_name)
        if on_path:
            return os.path.abspath(on_path)

    if os.name == "nt":
        launcher = os.path.join(nm_dir, f"{host_name}.cmd")
        if getattr(sys, "frozen", False):
            cmd_line = f'"{sys.executable}" native-host'
        else:
            cmd_line = f'"{sys.executable}" -m opendl native-host'
        with open(launcher, "w", encoding="utf-8") as f:
            f.write(f"@echo off\r\n{cmd_line}\r\n")
        return launcher

    launcher = os.path.join(nm_dir, f"{host_name}.sh")
    if getattr(sys, "frozen", False):
        cmd_line = f'exec "{sys.executable}" native-host'
    else:
        cmd_line = f'exec "{sys.executable}" -m opendl native-host'
    with open(launcher, "w", encoding="utf-8") as f:
        f.write(f"#!/bin/sh\n{cmd_line}\n")
    try:
        os.chmod(launcher, 0o700)
    except OSError:
        pass
    return launcher


def install_native_messaging_host(
    browser: str = "chrome",
    *,
    extension_ids: Optional[list[str]] = None,
    state_dir: Optional[str] = None,
    host_name: str = NATIVE_HOST_NAME,
) -> dict[str, Any]:
    """Write a native messaging launcher + manifest and register it for the current user."""
    b = (browser or "chrome").strip().lower()
    if b not in SUPPORTED_BROWSERS:
        raise ValueError(
            f"unsupported browser: {browser!r} (expected one of {', '.join(SUPPORTED_BROWSERS)})"
        )
    base_dir = os.path.abspath(state_dir or default_state_dir())
    nm_dir = os.path.join(base_dir, "native-host")
    os.makedirs(nm_dir, exist_ok=True)

    launcher = _resolve_launcher_path(nm_dir, host_name)
    eff_ids = extension_ids if (extension_ids and len(extension_ids) > 0) else None
    manifest = generate_native_messaging_manifest(
        b,
        extension_ids=eff_ids,
        executable=launcher,
        host_name=host_name,
    )

    if sys.platform == "win32":
        manifest_path = os.path.join(nm_dir, f"{host_name}.{b}.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        reg_keys = {
            "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{host_name}",
            "chromium": rf"Software\Chromium\NativeMessagingHosts\{host_name}",
            "edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{host_name}",
            "brave": rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{host_name}",
            "firefox": rf"Software\Mozilla\NativeMessagingHosts\{host_name}",
        }
        reg_path = reg_keys[b]
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, manifest_path)
        return {
            "ok": True,
            "browser": b,
            "launcher": launcher,
            "manifest": manifest_path,
            "registry_key": f"HKCU\\{reg_path}",
        }

    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        dirs = {
            "chrome": os.path.join(home, "Library", "Application Support", "Google", "Chrome", "NativeMessagingHosts"),
            "chromium": os.path.join(home, "Library", "Application Support", "Chromium", "NativeMessagingHosts"),
            "edge": os.path.join(home, "Library", "Application Support", "Microsoft Edge", "NativeMessagingHosts"),
            "brave": os.path.join(home, "Library", "Application Support", "BraveSoftware", "Brave-Browser", "NativeMessagingHosts"),
            "firefox": os.path.join(home, "Library", "Application Support", "Mozilla", "NativeMessagingHosts"),
        }
    else:
        dirs = {
            "chrome": os.path.join(home, ".config", "google-chrome", "NativeMessagingHosts"),
            "chromium": os.path.join(home, ".config", "chromium", "NativeMessagingHosts"),
            "edge": os.path.join(home, ".config", "microsoft-edge", "NativeMessagingHosts"),
            "brave": os.path.join(home, ".config", "BraveSoftware", "Brave-Browser", "NativeMessagingHosts"),
            "firefox": os.path.join(home, ".mozilla", "native-messaging-hosts"),
        }
    target_dir = dirs[b]
    os.makedirs(target_dir, exist_ok=True)
    manifest_path = os.path.join(target_dir, f"{host_name}.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return {
        "ok": True,
        "browser": b,
        "launcher": launcher,
        "manifest": manifest_path,
    }


def install_all_browsers(
    *,
    state_dir: Optional[str] = None,
    chrome_extension_ids: Optional[list[str]] = None,
    firefox_extension_ids: Optional[list[str]] = None,
    host_name: str = NATIVE_HOST_NAME,
) -> dict[str, Any]:
    """Register OpenDL's Native Messaging host for Chrome, Edge, Brave, Chromium, and Firefox."""
    installed: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for b in SUPPORTED_BROWSERS:
        eids = firefox_extension_ids if b == "firefox" else chrome_extension_ids
        try:
            installed[b] = install_native_messaging_host(
                b,
                extension_ids=eids,
                state_dir=state_dir,
                host_name=host_name,
            )
        except Exception as exc:
            errors[b] = str(exc)
    return {
        "ok": len(installed) > 0 and not errors,
        "chrome_extension_id": (chrome_extension_ids or [DEFAULT_CHROME_EXTENSION_ID])[0],
        "firefox_extension_id": (firefox_extension_ids or [DEFAULT_FIREFOX_EXTENSION_ID])[0],
        "installed": installed,
        "errors": errors,
    }


def _browser_manifest_targets(host_name: str = NATIVE_HOST_NAME) -> dict[str, str]:
    """Return registry keys (Windows) or manifest file paths (POSIX) for supported browsers."""
    if sys.platform == "win32":
        return {
            "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{host_name}",
            "chromium": rf"Software\Chromium\NativeMessagingHosts\{host_name}",
            "edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{host_name}",
            "brave": rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{host_name}",
            "firefox": rf"Software\Mozilla\NativeMessagingHosts\{host_name}",
        }
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return {
            "chrome": os.path.join(home, "Library", "Application Support", "Google", "Chrome", "NativeMessagingHosts", f"{host_name}.json"),
            "chromium": os.path.join(home, "Library", "Application Support", "Chromium", "NativeMessagingHosts", f"{host_name}.json"),
            "edge": os.path.join(home, "Library", "Application Support", "Microsoft Edge", "NativeMessagingHosts", f"{host_name}.json"),
            "brave": os.path.join(home, "Library", "Application Support", "BraveSoftware", "Brave-Browser", "NativeMessagingHosts", f"{host_name}.json"),
            "firefox": os.path.join(home, "Library", "Application Support", "Mozilla", "NativeMessagingHosts", f"{host_name}.json"),
        }
    return {
        "chrome": os.path.join(home, ".config", "google-chrome", "NativeMessagingHosts", f"{host_name}.json"),
        "chromium": os.path.join(home, ".config", "chromium", "NativeMessagingHosts", f"{host_name}.json"),
        "edge": os.path.join(home, ".config", "microsoft-edge", "NativeMessagingHosts", f"{host_name}.json"),
        "brave": os.path.join(home, ".config", "BraveSoftware", "Brave-Browser", "NativeMessagingHosts", f"{host_name}.json"),
        "firefox": os.path.join(home, ".mozilla", "native-messaging-hosts", f"{host_name}.json"),
    }


def installed_native_host_browsers(
    *,
    state_dir: Optional[str] = None,
    host_name: str = NATIVE_HOST_NAME,
) -> list[str]:
    """Return sorted browser names that currently have OpenDL's native host registered."""
    found: list[str] = []
    targets = _browser_manifest_targets(host_name)
    if sys.platform == "win32":
        import winreg
        for browser, reg_path in targets.items():
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
                    val, _kind = winreg.QueryValueEx(key, "")
                if val and os.path.isfile(str(val)):
                    found.append(browser)
            except OSError:
                continue
    else:
        for browser, path in targets.items():
            if os.path.isfile(path):
                found.append(browser)
    return sorted(found)


def remove_native_host_manifests(
    *,
    state_dir: Optional[str] = None,
    host_name: str = NATIVE_HOST_NAME,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove OpenDL's native messaging host registration and local launcher directory."""
    removed_browsers: list[str] = []
    removed_files: list[str] = []
    errors: dict[str, str] = {}
    targets = _browser_manifest_targets(host_name)
    if sys.platform == "win32":
        import winreg
        for browser, reg_path in targets.items():
            manifest_val = ""
            exists = False
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
                    val, _kind = winreg.QueryValueEx(key, "")
                    manifest_val = str(val or "")
                    exists = True
            except FileNotFoundError:
                continue
            except OSError as exc:
                errors[browser] = str(exc)
                continue
            if exists:
                removed_browsers.append(browser)
                if not dry_run:
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_path)
                    except OSError as exc:
                        errors[browser] = str(exc)
                if manifest_val and os.path.isfile(manifest_val):
                    removed_files.append(manifest_val)
                    if not dry_run:
                        try:
                            os.remove(manifest_val)
                        except OSError as exc:
                            errors[manifest_val] = str(exc)
    else:
        for browser, path in targets.items():
            if os.path.isfile(path):
                removed_browsers.append(browser)
                removed_files.append(path)
                if not dry_run:
                    try:
                        os.remove(path)
                    except OSError as exc:
                        errors[browser] = str(exc)
    base_dir = os.path.abspath(state_dir or default_state_dir())
    nm_dir = os.path.join(base_dir, "native-host")
    if os.path.isdir(nm_dir):
        removed_files.append(nm_dir)
        if not dry_run:
            import shutil
            try:
                shutil.rmtree(nm_dir)
            except OSError as exc:
                errors[nm_dir] = str(exc)
    return {
        "ok": not errors,
        "dry_run": dry_run,
        "removed_browsers": sorted(removed_browsers),
        "removed_paths": removed_files,
        "errors": errors,
    }


def ensure_native_host_registered(state_dir: Optional[str] = None) -> bool:
    """Best-effort, idempotent registration so browser auto-wake works without manual setup."""
    if os.environ.get("OPENDL_NO_NATIVE_REGISTER", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    if os.environ.get("PYTEST_CURRENT_TEST") or "unittest" in sys.modules:
        return False
    try:
        already = set(installed_native_host_browsers(state_dir=state_dir))
        if set(SUPPORTED_BROWSERS).issubset(already):
            return False
        res = install_all_browsers(state_dir=state_dir)
        return bool(res.get("installed"))
    except Exception:
        return False
