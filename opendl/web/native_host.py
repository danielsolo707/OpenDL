"""Browser extension Native Messaging host for OpenDL (Chrome / Edge / Firefox).

Implements the standard WebExtensions 4-byte little-endian length-prefixed JSON
stdio protocol and forwards an explicit allowlist of safe commands (`ping`, `add`,
`status`, `list`, `snail`) to the local loopback OpenDL daemon over HTTP(S) with
`Authorization: Bearer <token>`.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import urllib.error
import urllib.request
from typing import Any, BinaryIO, Optional
from urllib.parse import urlparse

from ..core.manager import default_db_path
from ..core.net import is_loopback_host
from .daemon import discover_running_daemon

MAX_NATIVE_MESSAGE_BYTES = 1024 * 1024  # 1 MiB Chromium native messaging limit
NATIVE_HOST_NAME = "com.opendl.native_host"
ALLOWED_COMMANDS = frozenset({"ping", "add", "status", "list", "snail"})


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


def _resolve_daemon(db_path: Optional[str], daemon_url: Optional[str], token: Optional[str]) -> tuple[str, Optional[str]]:
    if daemon_url:
        u = daemon_url.rstrip("/")
        tok = token or os.environ.get("OPENDL_TOKEN") or None
        return u, tok
    live = discover_running_daemon(db_path or default_db_path())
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
) -> dict[str, Any]:
    """Dispatch a single validated browser-extension command to the local daemon."""
    cmd = str(msg.get("cmd") or "").strip().lower()
    if cmd not in ALLOWED_COMMANDS:
        return {"ok": False, "error": f"unsupported command: {cmd!r}"}
    try:
        base_url, tok = _resolve_daemon(db_path, daemon_url, token)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    try:
        if cmd == "ping":
            return _daemon_call(base_url, tok, "GET", "/api/version")
        if cmd == "status":
            return _daemon_call(base_url, tok, "GET", "/api/status")
        if cmd == "list":
            return _daemon_call(base_url, tok, "GET", "/api/ls")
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
            for key in ("filename", "queue", "category", "on_duplicate", "backend"):
                if msg.get(key) is not None:
                    add_body[key] = str(msg[key])
            meta: dict[str, Any] = {"origin": "browser-extension"}
            if msg.get("referer"):
                meta["browser_headers"] = True
            if msg.get("post_data") is not None:
                meta["method"] = "POST"
                meta["post_data"] = str(msg["post_data"])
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
    resp = handle_native_request(msg, db_path=db_path, daemon_url=daemon_url, token=token)
    if req_id is not None and "id" not in resp:
        resp["id"] = req_id
    write_native_message(out_stream, resp)
    return True


def serve_native_host(
    *,
    db_path: Optional[str] = None,
    daemon_url: Optional[str] = None,
    token: Optional[str] = None,
) -> int:
    """Run the stdio native messaging event loop until stdin closes."""
    in_stream = sys.stdin.buffer
    out_stream = sys.stdout.buffer
    while run_native_host_once(in_stream, out_stream, db_path=db_path, daemon_url=daemon_url, token=token):
        pass
    return 0


def generate_native_messaging_manifest(
    browser: str = "chrome",
    *,
    extension_ids: list[str],
    executable: Optional[str] = None,
    host_name: str = NATIVE_HOST_NAME,
) -> dict[str, Any]:
    """Generate a Chromium/Edge or Firefox native messaging host manifest dict."""
    b = (browser or "chrome").strip().lower()
    if b not in ("chrome", "chromium", "edge", "firefox"):
        raise ValueError(f"unsupported browser: {browser!r} (expected chrome, chromium, edge, or firefox)")
    clean_ids = [str(eid).strip() for eid in (extension_ids or []) if str(eid).strip()]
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
