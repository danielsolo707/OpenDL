"""Headless HTTP JSON daemon with bearer token (Surge + aria2 RPC style)."""
from __future__ import annotations

import errno
import hmac
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, TypedDict
from urllib.parse import parse_qs, quote, unquote, urlparse

from .. import __version__
from ..core import DownloadManager
from ..core.model import Queue, Schedule, Status
from ..core.metrics import render_job_metrics
from ..core.net import is_loopback_host, is_loopback_url, urlopen_safe
from ..core.fsutil import write_secret_file

_TOKEN_FILE = "opendl.token"
_SESSION_COOKIE = "opendl_session"
_MAX_SESSIONS = 64
_PAIR_TTL = 120.0
_ALLOWED_DAEMON_META_KEYS = {
    "origin",
    "actor",
    "note",
    "tags",
    "post_process",
    "webhook",
    "aria2_args",
    "browser_headers",
    "referer",
}
_ALLOWED_DAEMON_ORIGINS = {"human", "web", "cli", "api"}
MAX_BODY = 1024 * 1024  # 1 MiB is plenty for JSON commands
_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0%" stop-color="#8a9bff"/><stop offset="100%" stop-color="#38e8df"/>'
    '</linearGradient></defs>'
    '<rect width="32" height="32" rx="8" fill="#0b1224"/>'
    '<path d="M16 6v13m0 0l-5-5m5 5l5-5M8 23h16" stroke="url(#g)" '
    'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
    '</svg>'
).encode("utf-8")


class _PairState(TypedDict):
    code: Optional[str]
    expires_at: float
    used: bool


class _BadRequest(ValueError):
    pass


class _Forbidden(PermissionError):
    pass


def validate_bind_policy(
    host: str,
    *,
    certfile: Optional[str] = None,
    keyfile: Optional[str] = None,
    allow_remote: bool = False,
) -> None:
    """Refuse non-loopback binds unless TLS AND explicit `--allow-remote` opt-in are both set."""
    if is_loopback_host(host):
        return
    if not certfile:
        raise ValueError(
            f"refusing non-loopback bind on {host!r} without TLS (--cert/--key) and --allow-remote"
        )
    if not allow_remote:
        raise ValueError(
            f"refusing non-loopback bind on {host!r} without explicit --allow-remote opt-in"
        )


def _sanitize_daemon_meta(raw_meta, body: dict, *, allow_exec_hooks: bool) -> dict:
    """Strictly allowlist client-supplied `meta` fields on daemon `/api/add`."""
    if raw_meta is None:
        meta_in = {}
    elif isinstance(raw_meta, dict):
        meta_in = raw_meta
    else:
        raise _BadRequest("meta must be a JSON object")

    unknown = set(meta_in.keys()) - _ALLOWED_DAEMON_META_KEYS
    if unknown:
        raise _BadRequest(f"disallowed meta field(s): {', '.join(sorted(unknown))}")

    has_aria2_args = bool(body.get("aria2_args")) or bool(meta_in.get("aria2_args"))
    if has_aria2_args and not allow_exec_hooks:
        raise _Forbidden("raw aria2_args are disabled; start daemon with --allow-exec-hooks to enable")

    out: dict = {}
    if "origin" in meta_in and meta_in["origin"] is not None:
        orig = str(meta_in["origin"]).strip().lower()
        if orig not in _ALLOWED_DAEMON_ORIGINS:
            raise _BadRequest(f"disallowed meta.origin: {meta_in['origin']!r}")
        out["origin"] = orig
    if "actor" in meta_in and meta_in["actor"] is not None:
        out["actor"] = str(meta_in["actor"])[:120]
    if "note" in meta_in and meta_in["note"] is not None:
        out["note"] = str(meta_in["note"])[:500]
    if "tags" in meta_in and meta_in["tags"] is not None:
        if not isinstance(meta_in["tags"], list) or not all(isinstance(t, str) for t in meta_in["tags"]):
            raise _BadRequest("meta.tags must be a list of strings")
        out["tags"] = [t[:64] for t in meta_in["tags"][:32]]

    pp_in = meta_in.get("post_process")
    if pp_in is not None:
        if not isinstance(pp_in, dict):
            raise _BadRequest("meta.post_process must be an object")
        bad_pp = set(pp_in.keys()) - {"extract"}
        if bad_pp:
            raise _BadRequest(f"disallowed post_process field(s): {', '.join(sorted(bad_pp))}")
        if pp_in.get("extract"):
            out["post_process"] = {"extract": True}
    if body.get("extract"):
        out.setdefault("post_process", {})["extract"] = True

    wh = body.get("webhook") if body.get("webhook") is not None else meta_in.get("webhook")
    if wh is not None and str(wh).strip():
        wh_s = str(wh).strip()
        if urlparse(wh_s).scheme.lower() not in ("http", "https"):
            raise _BadRequest("webhook URL must use http or https")
        out["webhook"] = wh_s

    if has_aria2_args:
        raw_args = body.get("aria2_args") if body.get("aria2_args") is not None else meta_in.get("aria2_args")
        if not isinstance(raw_args, list) or not all(isinstance(a, str) for a in raw_args):
            raise _BadRequest("aria2_args must be a list of strings")
        out["aria2_args"] = list(raw_args)

    if "browser_headers" in meta_in and meta_in["browser_headers"] is not None:
        if not isinstance(meta_in["browser_headers"], bool):
            raise _BadRequest("meta.browser_headers must be a boolean")
        out["browser_headers"] = meta_in["browser_headers"]

    if "referer" in meta_in and meta_in["referer"] is not None:
        ref_s = str(meta_in["referer"]).strip()
        if ref_s:
            if "\r" in ref_s or "\n" in ref_s or len(ref_s) > 2048:
                raise _BadRequest("meta.referer is invalid")
            if urlparse(ref_s).scheme.lower() not in ("http", "https"):
                raise _BadRequest("meta.referer must use http or https")
            out["referer"] = ref_s

    return out


class DaemonBindError(RuntimeError):
    """Raised when the daemon cannot bind its listening socket."""


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR allows a second process to bind the same port,
    # hiding "port already in use" errors and splitting traffic between two
    # daemons. Keep exclusive binds there via SO_EXCLUSIVEADDRUSE; SO_REUSEADDR
    # is only useful for quick TIME_WAIT restarts on POSIX.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _opt_int(val, default: Optional[int] = 0) -> Optional[int]:
    if val is None or val == "":
        return default
    return int(val)


def token_path_for_db(db_path: str) -> str:
    base = os.path.dirname(os.path.abspath(db_path)) or "."
    return os.path.join(base, _TOKEN_FILE)


def _token_path(mgr: DownloadManager) -> str:
    db_path = getattr(mgr, "db_path", None)
    if db_path:
        return token_path_for_db(db_path)
    return os.path.join(mgr.download_dir, _TOKEN_FILE)


def read_token_at(path: str) -> Optional[str]:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
                return tok or None
        except OSError:
            return None
    return None


def ensure_token_at(path: str, token: Optional[str] = None) -> str:
    if token:
        write_secret_file(path, token)
        return token
    existing = read_token_at(path)
    if existing:
        return existing
    new_token = secrets.token_hex(18)
    write_secret_file(path, new_token)
    return new_token


def daemon_info_path(db_path: str) -> str:
    return os.path.abspath(db_path) + ".daemon.json"


def is_pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            windll = getattr(ctypes, "windll", None)
            if windll is None:
                return False
            k32 = windll.kernel32
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return k32.GetLastError() == 5  # ACCESS_DENIED -> exists
            try:
                code = ctypes.c_uint32()
                if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            pass
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def write_daemon_info(mgr: DownloadManager, host: str, port: int, scheme: str) -> str:
    path = daemon_info_path(mgr.db_path)
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    if ":" in connect_host and not connect_host.startswith("["):
        connect_host = f"[{connect_host}]"
    payload = {
        "pid": os.getpid(),
        "host": host,
        "port": int(port),
        "scheme": scheme,
        "url": f"{scheme}://{connect_host}:{int(port)}",
        "db_path": os.path.abspath(mgr.db_path),
        "token_path": _token_path(mgr),
        "started_at": time.time(),
    }
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
    return path


def remove_daemon_info(db_path: str, only_pid: Optional[int] = None) -> None:
    path = daemon_info_path(db_path)
    if not os.path.exists(path):
        return
    if only_pid is not None:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if int(data.get("pid") or 0) != int(only_pid):
                return
        except Exception:
            pass
    try:
        os.remove(path)
    except OSError:
        pass


def discover_running_daemon(db_path: str) -> Optional[dict]:
    path = daemon_info_path(db_path)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
    except Exception:
        return None
    pid = int(info.get("pid") or 0)
    if not is_pid_alive(pid):
        remove_daemon_info(db_path, only_pid=pid or None)
        return None
    url = str(info.get("url") or "").rstrip("/")
    if not url:
        return None
    tok = None
    tok_path = info.get("token_path")
    if tok_path and os.path.isfile(tok_path):
        try:
            with open(tok_path, encoding="utf-8") as f:
                tok = f.read().strip() or None
        except OSError:
            pass
    ssl_ctx = ssl._create_unverified_context() if (url.startswith("https://") and is_loopback_url(url)) else None
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        f"{url}/api/version",
        headers={"Authorization": f"Bearer {tok}"} if tok else {},
    )
    try:
        with urlopen_safe(req, timeout=1.5, ssl_context=ssl_ctx) as r:
            if r.status == 200:
                return {**info, "token": tok}
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return {**info, "token": tok}
    except Exception:
        return None
    return None


def read_token(mgr: DownloadManager) -> str | None:
    return read_token_at(_token_path(mgr))


def ensure_token(mgr: DownloadManager, token: str | None = None) -> str:
    return ensure_token_at(_token_path(mgr), token)


def _job_with_segments(job) -> dict:
    """Return job dict enriched with real per-segment completion percentages from disk."""
    d = job.to_dict()
    conns = max(1, int(d.get("connections") or 1))
    status = d.get("status")
    dest = d.get("dest")
    if status == Status.COMPLETED.value:
        d["segments"] = [100.0] * conns
        return d
    if dest:
        meta_path = dest + ".opendl"
        parts_dir = dest + ".opendl-parts"
        part_path = dest + ".part"
        try:
            if os.path.isfile(meta_path):
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
                if isinstance(meta, dict) and meta.get("version") == 2 and isinstance(meta.get("spans"), list) and meta["spans"]:
                    out = []
                    for sp in meta["spans"]:
                        if not isinstance(sp, (list, tuple)) or len(sp) != 3:
                            continue
                        s, done, e = int(sp[0]), int(sp[1]), int(sp[2])
                        want = max(1, e - s + 1)
                        out.append(round(min(100.0, max(0.0, done) * 100.0 / want), 1))
                    if out:
                        d["segments"] = out
                        return d
                segs = meta.get("segments") if isinstance(meta, dict) else None
                if isinstance(segs, list) and segs and os.path.isdir(parts_dir):
                    out = []
                    for idx, bounds in enumerate(segs):
                        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                            continue
                        s, e = int(bounds[0]), int(bounds[1])
                        want = max(1, e - s + 1)
                        segfile = os.path.join(parts_dir, f"seg_{idx:06d}")
                        have = os.path.getsize(segfile) if os.path.isfile(segfile) else 0
                        out.append(round(min(100.0, have * 100.0 / want), 1))
                    if out:
                        d["segments"] = out
                        return d
            if os.path.isfile(part_path) and (d.get("total") or 0) > 0:
                have = os.path.getsize(part_path)
                d["segments"] = [round(min(100.0, have * 100.0 / int(d["total"])), 1)]
                return d
        except Exception:
            pass
    pct = round(min(100.0, max(0.0, float(d.get("progress") or 0.0))), 1)
    d["segments"] = [pct]
    return d


def _open_path_in_file_manager(target: str) -> str:
    """Reveal a downloaded file or open a folder without executing the file."""
    path = os.path.abspath(target)
    is_file = os.path.isfile(path)
    folder = os.path.dirname(path) if is_file else path
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"folder not found: {folder}")
    if os.name == "nt":
        if is_file:
            subprocess.Popen(["explorer", f"/select,{path}"], close_fds=True)
        else:
            subprocess.Popen(["explorer", folder], close_fds=True)
    elif sys.platform == "darwin":
        if is_file:
            subprocess.Popen(["open", "-R", path], close_fds=True)
        else:
            subprocess.Popen(["open", folder], close_fds=True)
    else:
        opener = shutil.which("xdg-open")
        if not opener:
            raise RuntimeError("xdg-open is not installed on this system")
        subprocess.Popen([opener, folder], close_fds=True)
    return path if is_file else folder


def _dashboard_url(host: str, port: int, scheme: str) -> str:
    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    if ":" in connect_host and not connect_host.startswith("["):
        connect_host = f"[{connect_host}]"
    return f"{scheme}://{connect_host}:{int(port)}/"


def _bind_error_message(host: str, port: int, exc: OSError) -> str:
    code = getattr(exc, "winerror", None) or exc.errno
    if code in (errno.EADDRINUSE, 10048, 48, 98):
        reason = (
            f"port {port} is already in use. Another OpenDL daemon or local app may own it; "
            "run `opendl server status`, stop the other program, or pick another port with `--port`."
        )
    elif code in (errno.EACCES, 13, 10013):
        reason = (
            f"permission denied binding port {port}. Choose a non-privileged port (for example `--port 1701`)."
        )
    else:
        reason = str(exc)
    return f"cannot start OpenDL daemon on {host}:{port}: {reason}"


def serve(
    mgr: DownloadManager,
    host: str = "127.0.0.1",
    port: int = 1700,
    token: str | None = None,
    certfile: str | None = None,
    keyfile: str | None = None,
    *,
    allow_remote: bool = False,
    allow_exec_hooks: bool = False,
    open_browser: bool = False,
):
    validate_bind_policy(host, certfile=certfile, keyfile=keyfile, allow_remote=allow_remote)
    token = ensure_token(mgr, token)
    scheme = "https" if certfile else "http"
    pair_code = secrets.token_urlsafe(24) if open_browser else None
    handler_cls = _make_handler(
        mgr,
        token,
        allow_exec_hooks=allow_exec_hooks,
        allow_remote=allow_remote,
        secure_cookie=(scheme == "https"),
        pair_code=pair_code,
    )
    try:
        httpd = _ReuseThreadingHTTPServer((host, port), handler_cls)
    except OSError as exc:
        try:
            mgr.stop()
        except Exception:
            pass
        raise DaemonBindError(_bind_error_message(host, port, exc)) from exc
    actual_port = httpd.server_address[1]
    if certfile:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile, keyfile or None)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    write_daemon_info(mgr, host, actual_port, scheme)
    # Never print the secret itself; it lives in a 0600 file.
    print(f"OpenDL daemon listening on {scheme}://{host}:{actual_port}")
    print(f"token file: {_token_path(mgr)}")
    if open_browser and pair_code:
        base_url = _dashboard_url(host, actual_port, scheme)
        pair_url = f"{base_url}#pair={quote(pair_code, safe='')}"
        opened = False
        try:
            opened = bool(webbrowser.open(pair_url))
        except Exception:
            opened = False
        if opened:
            print("Dashboard opened in your browser with a one-time sign-in link.")
        else:
            print(
                f"Open {base_url} in your browser, then paste the token from `opendl token` to sign in."
            )
    if allow_exec_hooks:
        print("WARNING: --allow-exec-hooks enabled (queue hooks and aria2_args accepted via daemon API)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        remove_daemon_info(mgr.db_path, only_pid=os.getpid())
        mgr.stop()
        httpd.server_close()


def _make_handler(
    mgr: DownloadManager,
    token: str,
    *,
    allow_exec_hooks: bool = False,
    allow_remote: bool = False,
    secure_cookie: bool = False,
    pair_code: Optional[str] = None,
):
    token_box = [token]
    token_lock = threading.Lock()
    sessions: deque[str] = deque()
    pair_state: _PairState = {
        "code": pair_code,
        "expires_at": time.monotonic() + _PAIR_TTL if pair_code else 0.0,
        "used": False,
    }

    def _mint_session_locked() -> str:
        sid = secrets.token_urlsafe(32)
        sessions.append(sid)
        while len(sessions) > _MAX_SESSIONS:
            sessions.popleft()
        return sid

    def _consume_pair_locked(supplied: str) -> bool:
        code = pair_state["code"]
        if not code or pair_state["used"]:
            return False
        if time.monotonic() > pair_state["expires_at"]:
            pair_state["used"] = True
            return False
        if supplied and hmac.compare_digest(supplied, code):
            pair_state["used"] = True
            return True
        return False

    def _session_cookie_header(sid: str, *, clear: bool = False) -> str:
        attrs = [f"{_SESSION_COOKIE}={'' if clear else sid}", "Path=/", "HttpOnly", "SameSite=Strict"]
        if clear:
            attrs.append("Max-Age=0")
        if secure_cookie:
            attrs.append("Secure")
        return "; ".join(attrs)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _extract_session_cookie(self) -> Optional[str]:
            raw_cookie = self.headers.get("Cookie")
            if not raw_cookie:
                return None
            jar = SimpleCookie()
            try:
                jar.load(raw_cookie)
            except Exception:
                return None
            m = jar.get(_SESSION_COOKIE)
            return m.value if m and m.value else None

        def _auth_method(self) -> Optional[str]:
            """Authenticate via Authorization: Bearer header or HttpOnly session cookie (never query string)."""
            with token_lock:
                cur_tok = token_box[0]
                active_sessions = list(sessions)
            auth = self.headers.get("Authorization", "")
            if auth and hmac.compare_digest(auth, f"Bearer {cur_tok}"):
                return "bearer"
            sid = self._extract_session_cookie()
            if sid and any(hmac.compare_digest(sid, s) for s in active_sessions):
                return "cookie"
            return None

        def _auth_ok(self) -> bool:
            return self._auth_method() is not None

        def _csrf_ok(self) -> bool:
            """CSRF defense-in-depth for cookie-authenticated state-changing requests."""
            if self.headers.get("X-OpenDL-CSRF") != "1":
                return False
            origin = self.headers.get("Origin")
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            if origin and host_hdr:
                orig_netloc = (urlparse(origin).netloc or "").strip().lower()
                if orig_netloc != host_hdr:
                    return False
            return True

        def _security_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")

        def _send_bytes(
            self,
            body: bytes,
            content_type: str,
            code: int = 200,
            cache_control: str = "no-store",
            csp: str | None = None,
            extra_headers: Optional[list[tuple[str, str]]] = None,
        ):
            try:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Length", str(len(body)))
                self._security_headers()
                if csp:
                    self.send_header("Content-Security-Policy", csp)
                for hk, hv in (extra_headers or []):
                    self.send_header(hk, hv)
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _send_html(self, html: str, code=200, csp: str | None = None):
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", code=code, cache_control="no-store", csp=csp)

        def _send(self, obj, code=200, extra_headers: Optional[list[tuple[str, str]]] = None):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(body, "application/json", code=code, cache_control="no-store", extra_headers=extra_headers)

        def _drain_small_body(self) -> None:
            """Drain small unread POST bodies before early 401/403 responses to avoid Windows TCP RST."""
            try:
                n = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                return
            if 0 < n <= 65536:
                try:
                    self.rfile.read(n)
                except OSError:
                    pass

        def _body(self) -> dict:
            try:
                n = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError as e:
                raise _BadRequest("invalid Content-Length") from e
            if n <= 0:
                return {}
            if n > MAX_BODY:
                self.close_connection = True
                raise ValueError(f"request body too large ({n} > {MAX_BODY} bytes)")
            raw = self.rfile.read(n)
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception as e:
                raise _BadRequest("invalid JSON body") from e
            if not isinstance(obj, dict):
                raise _BadRequest("JSON body must be an object")
            return obj

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/favicon.ico":
                self._send_bytes(_FAVICON_SVG, "image/svg+xml", code=200, cache_control="public, max-age=86400")
                return
            if path in ("/", "/dashboard"):
                from .dashboard import render_dashboard
                nonce = secrets.token_urlsafe(16)
                csp = (
                    "default-src 'self'; "
                    f"script-src 'nonce-{nonce}'; "
                    "style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; connect-src 'self'; "
                    "base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
                )
                self._send_html(render_dashboard(nonce), csp=csp)
                return
            if not self._auth_ok():
                self._send({"ok": False, "error": "unauthorized"}, 401)
                return
            if path == "/metrics":
                body = render_job_metrics(mgr.stats()).encode()
                self._send_bytes(body, "text/plain", code=200)
                return
            try:
                qs = parse_qs(parsed.query)
                if path == "/api/version":
                    self._send({"ok": True, "version": __version__})
                elif path == "/api/config":
                    cfg = mgr.get_config()
                    cfg["version"] = __version__
                    cfg["allow_exec_hooks"] = bool(allow_exec_hooks)
                    self._send({"ok": True, "data": cfg})
                elif path == "/api/snapshot":
                    sel_id = (qs.get("job_id") or [""])[0] or None
                    sel_job = mgr.get(sel_id) if sel_id else None
                    self._send({
                        "ok": True,
                        "data": {
                            "stats": mgr.stats(),
                            "jobs": [j.to_dict() for j in mgr.list()],
                            "selected": _job_with_segments(sel_job) if sel_job else None,
                            "config": {
                                "max_concurrent": mgr.max_concurrent,
                                "speed_limit": mgr.speed_limit,
                                "default_connections": mgr.default_connections,
                                "proxy_mode": getattr(mgr, "proxy_mode", "system"),
                                "duplicate_policy": getattr(mgr, "duplicate_policy", "smart"),
                                "traffic_mode": getattr(mgr, "traffic_mode", "high"),
                                "snail_mode": getattr(mgr, "traffic_mode", "high") == "snail",
                                "prevent_sleep": getattr(mgr, "prevent_sleep", "off"),
                                "max_connections_per_host": getattr(mgr, "max_connections_per_host", 8),
                                "max_total_connections": getattr(mgr, "max_total_connections", 32),
                                "allow_exec_hooks": bool(allow_exec_hooks),
                            },
                        },
                    })
                elif path in ("/api/ls", "/api/list"):
                    status = (qs.get("status") or [""])[0] or None
                    queue = (qs.get("queue") or [""])[0] or None
                    self._send({"ok": True, "data": [j.to_dict() for j in mgr.list(status=status, queue=queue)]})
                elif path.startswith("/api/jobs/"):
                    jid = unquote(path[len("/api/jobs/"):].strip("/"))
                    j = mgr.get(jid)
                    if not j:
                        self._send({"ok": False, "error": "not found"}, 404)
                    else:
                        self._send({"ok": True, "data": _job_with_segments(j)})
                elif path == "/api/status":
                    self._send({"ok": True, "data": mgr.stats()})
                elif path == "/api/events":
                    lim_raw = (qs.get("limit") or ["100"])[0]
                    try:
                        lim = max(1, min(int(lim_raw), 500))
                    except ValueError:
                        lim = 100
                    self._send({"ok": True, "data": mgr.store.list_events(lim)})
                elif path == "/api/schedules":
                    self._send({"ok": True, "data": [s.to_dict() for s in mgr.list_schedules()]})
                elif path == "/api/queues":
                    self._send({"ok": True, "data": [q.__dict__ for q in mgr.list_queues()]})
                else:
                    self._send({"ok": False, "error": "not found"}, 404)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            except Exception as e:  # noqa
                self._send({"ok": False, "error": str(e)}, 500)

        def do_POST(self):
            path = urlparse(self.path).path
            if path == "/api/auth/pair":
                if not self._csrf_ok():
                    self._drain_small_body()
                    self._send({"ok": False, "error": "CSRF check failed"}, 403)
                    return
                try:
                    body = self._body()
                except _BadRequest as e:
                    self._send({"ok": False, "error": str(e)}, 400)
                    return
                except ValueError as e:
                    self._send({"ok": False, "error": str(e)}, 413)
                    return
                supplied = str(body.get("code") or "").strip()
                with token_lock:
                    valid = _consume_pair_locked(supplied)
                    sid = _mint_session_locked() if valid else None
                if not valid or sid is None:
                    self._send({"ok": False, "error": "invalid or expired pairing code"}, 401)
                    return
                self._send(
                    {"ok": True},
                    extra_headers=[("Set-Cookie", _session_cookie_header(sid))],
                )
                return
            if path == "/api/auth/login":
                if not self._csrf_ok():
                    self._drain_small_body()
                    self._send({"ok": False, "error": "CSRF check failed"}, 403)
                    return
                try:
                    body = self._body()
                except _BadRequest as e:
                    self._send({"ok": False, "error": str(e)}, 400)
                    return
                except ValueError as e:
                    self._send({"ok": False, "error": str(e)}, 413)
                    return
                supplied = str(body.get("token") or "").strip()
                with token_lock:
                    cur_tok = token_box[0]
                    valid = bool(supplied) and hmac.compare_digest(supplied, cur_tok)
                    sid = _mint_session_locked() if valid else None
                    if valid:
                        pair_state["used"] = True
                if not valid or sid is None:
                    self._send({"ok": False, "error": "unauthorized"}, 401)
                    return
                self._send(
                    {"ok": True},
                    extra_headers=[("Set-Cookie", _session_cookie_header(sid))],
                )
                return

            auth_kind = self._auth_method()
            if auth_kind is None:
                self._drain_small_body()
                self._send({"ok": False, "error": "unauthorized"}, 401)
                return
            if auth_kind == "cookie" and not self._csrf_ok():
                self._drain_small_body()
                self._send({"ok": False, "error": "CSRF check failed"}, 403)
                return
            try:
                body = self._body()
            except _BadRequest as e:
                self._send({"ok": False, "error": str(e)}, 400)
                return
            except ValueError as e:
                self._send({"ok": False, "error": str(e)}, 413)
                return
            try:
                if path == "/api/auth/logout":
                    sid = self._extract_session_cookie()
                    if sid:
                        with token_lock:
                            try:
                                sessions.remove(sid)
                            except ValueError:
                                pass
                    self._send(
                        {"ok": True},
                        extra_headers=[("Set-Cookie", _session_cookie_header("", clear=True))],
                    )
                    return
                if path == "/api/add":
                    raw_urls = body.get("urls")
                    if isinstance(raw_urls, str):
                        urls = [raw_urls] if raw_urls.strip() else []
                    elif isinstance(raw_urls, list):
                        urls = [str(u) for u in raw_urls if isinstance(u, str) and u.strip()]
                    elif raw_urls is not None:
                        raise _BadRequest("urls must be a list of strings")
                    elif body.get("url"):
                        urls = [str(body["url"])]
                    else:
                        urls = []
                    if not urls:
                        raise _BadRequest("url or urls is required")

                    meta = _sanitize_daemon_meta(body.get("meta"), body, allow_exec_hooks=allow_exec_hooks)

                    conns_val = _opt_int(body.get("connections"), None)
                    on_dup = body.get("on_duplicate") or "policy"
                    jobs = [
                        mgr.add(
                            u,
                            filename=body.get("filename"),
                            queue=str(body.get("queue") or "default"),
                            priority=_opt_int(body.get("priority"), 0) or 0,
                            connections=conns_val,
                            speed_limit=max(0, _opt_int(body.get("speed_limit"), 0) or 0),
                            backend=body.get("backend"),
                            checksum=body.get("checksum"),
                            checksum_type=str(body.get("checksum_type") or "sha256"),
                            retries=max(0, (_opt_int(body.get("retries"), 3) or 0) if body.get("retries") is not None else 3),
                            category=body.get("category"),
                            dest_dir=body.get("output") or body.get("dest_dir"),
                            mirrors=body.get("mirrors") if isinstance(body.get("mirrors"), list) else None,
                            meta=meta or None,
                            on_duplicate=on_dup,
                        )
                        for u in urls
                    ]
                    out_jobs = []
                    for j in jobs:
                        jd = j.to_dict()
                        jd["duplicate"] = bool(getattr(j, "_duplicate", False))
                        jd["duplicate_action"] = getattr(j, "_duplicate_action", "queued")
                        out_jobs.append(jd)
                    self._send({"ok": True, "data": out_jobs})
                elif path == "/api/pause":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.pause(str(jid))})
                elif path == "/api/resume":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.resume(str(jid))})
                elif path == "/api/cancel":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.cancel(str(jid))})
                elif path == "/api/pause_all":
                    qf = body.get("queue")
                    jobs = mgr.list(queue=str(qf)) if qf else mgr.list()
                    n = sum(1 for j in jobs if j.status in (Status.ACTIVE, Status.QUEUED) and mgr.pause(j.id))
                    self._send({"ok": True, "count": n})
                elif path == "/api/resume_all":
                    qf = body.get("queue")
                    jobs = mgr.list(queue=str(qf)) if qf else mgr.list()
                    n = sum(1 for j in jobs if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED) and mgr.resume(j.id))
                    self._send({"ok": True, "count": n})
                elif path == "/api/cancel_all":
                    qf = body.get("queue")
                    jobs = mgr.list(queue=str(qf)) if qf else mgr.list()
                    n = sum(1 for j in jobs if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED) and mgr.cancel(j.id))
                    self._send({"ok": True, "count": n})
                elif path == "/api/rm":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.remove(str(jid), purge=bool(body.get("purge", False)))})
                elif path == "/api/limit":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.set_limit(str(jid), _opt_int(body.get("bytes_per_sec"), 0) or 0)})
                elif path == "/api/concurrency":
                    n = mgr.set_max_concurrent(_opt_int(body.get("value"), mgr.max_concurrent) or mgr.max_concurrent)
                    self._send({"ok": True, "max_concurrent": n})
                elif path == "/api/refresh":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.refresh(str(jid), body.get("url"))})
                elif path == "/api/priority":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    ok = mgr.set_priority(
                        str(jid),
                        body.get("priority", 0),
                        preempt=bool(body.get("preempt", False)),
                    )
                    self._send({"ok": ok})
                elif path == "/api/prioritize_now":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.prioritize_now(str(jid))})
                elif path == "/api/queue_add":
                    name = body.get("name")
                    if not name:
                        raise _BadRequest("name is required")
                    qname = str(name)
                    existing_q = mgr.store.get_queue(qname)
                    has_hook_input = bool(body.get("on_success")) or bool(body.get("on_stop"))
                    if has_hook_input and not allow_exec_hooks:
                        raise _Forbidden(
                            "queue shell hooks are disabled; start daemon with --allow-exec-hooks to enable"
                        )
                    if allow_exec_hooks:
                        on_success = body.get("on_success") or None
                        on_stop = body.get("on_stop") or None
                    else:
                        # Preserve any pre-existing CLI-configured hooks when editing other queue fields.
                        on_success = existing_q.on_success if existing_q else None
                        on_stop = existing_q.on_stop if existing_q else None
                    mgr.add_queue(Queue(
                        name=qname,
                        concurrency=max(1, _opt_int(body.get("concurrency"), 4) or 4),
                        priority=_opt_int(body.get("priority"), 0) or 0,
                        speed_limit=max(0, _opt_int(body.get("speed_limit"), 0) or 0),
                        default_dir=body.get("default_dir") or None,
                        on_success=on_success,
                        on_stop=on_stop,
                    ))
                    self._send({"ok": True})
                elif path == "/api/queue_rm":
                    name = body.get("name")
                    if not name:
                        raise _BadRequest("name is required")
                    self._send({"ok": mgr.remove_queue(str(name))})
                elif path == "/api/config":
                    cfg = mgr.update_config(
                        max_concurrent=body.get("max_concurrent"),
                        speed_limit=body.get("speed_limit"),
                        default_connections=body.get("default_connections"),
                        backend=body.get("backend"),
                        auto_categorize=body.get("auto_categorize"),
                        download_dir=body.get("download_dir"),
                        tui_theme=body.get("tui_theme"),
                        proxy_mode=body.get("proxy_mode"),
                        proxy_url=body.get("proxy_url"),
                        duplicate_policy=body.get("duplicate_policy"),
                        user_agent=body.get("user_agent"),
                        max_connections_per_host=body.get("max_connections_per_host"),
                        max_total_connections=body.get("max_total_connections"),
                        traffic_mode=body.get("traffic_mode"),
                        snail_speed_limit=body.get("snail_speed_limit"),
                        prevent_sleep=body.get("prevent_sleep"),
                    )
                    self._send({"ok": True, "data": cfg})
                elif path == "/api/snail":
                    raw_en = body.get("enabled")
                    enabled = None if raw_en is None else bool(raw_en)
                    cfg = mgr.toggle_snail_mode(enabled)
                    self._send({"ok": True, "data": cfg})
                elif path == "/api/job_edit":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    ok = mgr.update_job(
                        str(jid),
                        url=body.get("url"),
                        priority=body.get("priority"),
                        queue=body.get("queue"),
                        connections=body.get("connections"),
                        speed_limit=body.get("speed_limit"),
                        backend=body.get("backend"),
                        category=body.get("category"),
                    )
                    self._send({"ok": ok})
                elif path == "/api/checksum":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send(mgr.verify_job_checksum(str(jid), body.get("checksum_type")))
                elif path == "/api/domain_limit":
                    dom = body.get("domain")
                    if not dom:
                        raise _BadRequest("domain is required")
                    limits = mgr.set_domain_limit(str(dom), _opt_int(body.get("rate"), 0) or 0)
                    self._send({"ok": True, "data": limits})
                elif path == "/api/domain_auth":
                    dom = body.get("domain")
                    if not dom:
                        raise _BadRequest("domain is required")
                    auth_map = mgr.set_domain_auth(
                        str(dom),
                        username=body.get("username"),
                        password=body.get("password"),
                        cookie=body.get("cookie"),
                        insecure_tls=body.get("insecure_tls"),
                        remove=bool(body.get("remove", False)),
                    )
                    self._send({"ok": True, "data": auth_map})
                elif path == "/api/purge_completed":
                    cnt = mgr.purge_completed(remove_files=bool(body.get("remove_files", False)))
                    self._send({"ok": True, "count": cnt})
                elif path == "/api/schedule":
                    allowed = {
                        "id", "target", "kind", "at", "interval_seconds",
                        "days", "start", "stop", "tz", "enabled", "queue", "url",
                    }
                    clean = {k: v for k, v in body.items() if k in allowed}
                    s = Schedule(**clean)
                    mgr.add_schedule(s)
                    self._send({"ok": True, "data": s.to_dict()})
                elif path == "/api/schedule_toggle":
                    sid = body.get("id")
                    if not sid:
                        raise _BadRequest("id is required")
                    en = mgr.toggle_schedule(str(sid), body.get("enabled"))
                    self._send({"ok": en is not None, "enabled": en})
                elif path == "/api/schedule_rm":
                    sid = body.get("id")
                    if not sid:
                        raise _BadRequest("id is required")
                    mgr.remove_schedule(str(sid))
                    self._send({"ok": True})
                elif path == "/api/open_folder":
                    if allow_remote or not is_loopback_host(str(self.client_address[0])):
                        raise _Forbidden("open_folder is only available on a local loopback daemon")
                    jid = str(body.get("id") or "").strip()
                    if jid:
                        job = mgr.get(jid)
                        if not job:
                            self._send({"ok": False, "error": "not found"}, 404)
                            return
                        cand = job.dest or mgr.download_dir
                        if not os.path.exists(cand):
                            parent = os.path.dirname(os.path.abspath(cand))
                            cand = parent if os.path.isdir(parent) else mgr.download_dir
                    else:
                        cand = mgr.download_dir
                    try:
                        opened = _open_path_in_file_manager(cand)
                    except FileNotFoundError as exc:
                        self._send({"ok": False, "error": str(exc)}, 404)
                        return
                    self._send({"ok": True, "path": opened})
                elif path == "/api/token_rotate":
                    new_tok = ensure_token(mgr, secrets.token_hex(18))
                    new_sid = None
                    with token_lock:
                        token_box[0] = new_tok
                        sessions.clear()
                        pair_state["used"] = True
                        if auth_kind == "cookie":
                            new_sid = _mint_session_locked()
                    extra = [("Set-Cookie", _session_cookie_header(new_sid))] if new_sid else None
                    self._send({"ok": True, "token": new_tok}, extra_headers=extra)
                elif path == "/api/stop":
                    self._send({"ok": True})
                    threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
                else:
                    self._send({"ok": False, "error": "not found"}, 404)
            except _Forbidden as e:
                self._send({"ok": False, "error": str(e)}, 403)
            except (_BadRequest, ValueError, TypeError) as e:
                self._send({"ok": False, "error": str(e)}, 400)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            except Exception as e:  # noqa
                self._send({"ok": False, "error": str(e)}, 500)

    return Handler


def _shutdown(server):
    server.shutdown()
