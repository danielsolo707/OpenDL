"""Headless HTTP JSON daemon with bearer token (Surge + aria2 RPC style)."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from .. import __version__
from ..core import DownloadManager, aria2c_available, ytdlp_available
from ..core.model import Queue, Schedule, Status
from ..core.metrics import render_job_metrics
from ..core.net import urlopen_safe
from ..core.fsutil import secure_file_permissions

_TOKEN_FILE = "opendl.token"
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


class _BadRequest(ValueError):
    pass


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _opt_int(val, default: Optional[int] = 0) -> Optional[int]:
    if val is None or val == "":
        return default
    return int(val)


def _token_path(mgr: DownloadManager) -> str:
    base = os.path.dirname(os.path.abspath(mgr.db_path)) if getattr(mgr, "db_path", None) else mgr.download_dir
    return os.path.join(base, _TOKEN_FILE)


def daemon_info_path(db_path: str) -> str:
    return os.path.abspath(db_path) + ".daemon.json"


def is_pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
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
    ssl_ctx = ssl._create_unverified_context() if url.startswith("https://") else None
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
    path = _token_path(mgr)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
                return tok or None
        except OSError:
            return None
    return None


def ensure_token(mgr: DownloadManager, token: str | None = None) -> str:
    path = _token_path(mgr)
    if token:
        with open(path, "w", encoding="utf-8") as f:
            f.write(token)
        secure_file_permissions(path)
        return token
    existing = read_token(mgr)
    if existing:
        return existing
    token = secrets.token_hex(18)
    with open(path, "w", encoding="utf-8") as f:
        f.write(token)
    secure_file_permissions(path)
    return token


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


def serve(mgr: DownloadManager, host: str = "127.0.0.1", port: int = 1700,
          token: str | None = None, certfile: str | None = None,
          keyfile: str | None = None):
    token = ensure_token(mgr, token)
    scheme = "https" if certfile else "http"
    handler_cls = _make_handler(mgr, token)
    httpd = _ReuseThreadingHTTPServer((host, port), handler_cls)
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
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        remove_daemon_info(mgr.db_path, only_pid=os.getpid())
        mgr.stop()
        httpd.server_close()


def _make_handler(mgr: DownloadManager, token: str):
    token_box = [token]
    token_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _auth_ok(self) -> bool:
            with token_lock:
                cur_tok = token_box[0]
            auth = self.headers.get("Authorization", "")
            if hmac.compare_digest(auth, f"Bearer {cur_tok}"):
                return True
            q = parse_qs(urlparse(self.path).query)
            supplied = (q.get("token") or [""])[0]
            return bool(supplied) and hmac.compare_digest(supplied, cur_tok)

        def _security_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")

        def _send_bytes(self, body: bytes, content_type: str, code: int = 200, cache_control: str = "no-store", csp: str | None = None):
            try:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", cache_control)
                self.send_header("Content-Length", str(len(body)))
                self._security_headers()
                if csp:
                    self.send_header("Content-Security-Policy", csp)
                self.end_headers()
                if body:
                    self.wfile.write(body)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True

        def _send_html(self, html: str, code=200, csp: str | None = None):
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", code=code, cache_control="no-store", csp=csp)

        def _send(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(body, "application/json", code=code, cache_control="no-store")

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
                    self._send({"ok": True, "data": cfg})
                elif path == "/api/snapshot":
                    sel_id = (qs.get("job_id") or [None])[0]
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
                            },
                        },
                    })
                elif path in ("/api/ls", "/api/list"):
                    status = (qs.get("status") or [None])[0]
                    queue = (qs.get("queue") or [None])[0]
                    self._send({"ok": True, "data": [j.to_dict() for j in mgr.list(status=status, queue=queue)]})
                elif path.startswith("/api/jobs/"):
                    jid = path[len("/api/jobs/"):].strip("/")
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
            if not self._auth_ok():
                self._send({"ok": False, "error": "unauthorized"}, 401)
                return
            path = urlparse(self.path).path
            try:
                body = self._body()
            except _BadRequest as e:
                self._send({"ok": False, "error": str(e)}, 400)
                return
            except ValueError as e:
                self._send({"ok": False, "error": str(e)}, 413)
                return
            try:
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

                    meta = dict(body.get("meta") or {}) if isinstance(body.get("meta"), dict) else {}
                    if body.get("extract"):
                        meta.setdefault("post_process", {})["extract"] = True
                    if body.get("webhook"):
                        meta["webhook"] = str(body["webhook"])
                    if body.get("aria2_args") and isinstance(body.get("aria2_args"), list):
                        meta["aria2_args"] = [str(a) for a in body["aria2_args"]]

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
                            retries=max(0, _opt_int(body.get("retries"), 3) if body.get("retries") is not None else 3),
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
                    mgr.add_queue(Queue(
                        name=str(name),
                        concurrency=max(1, _opt_int(body.get("concurrency"), 4) or 4),
                        priority=_opt_int(body.get("priority"), 0) or 0,
                        speed_limit=max(0, _opt_int(body.get("speed_limit"), 0) or 0),
                        default_dir=body.get("default_dir") or None,
                        on_success=body.get("on_success") or None,
                        on_stop=body.get("on_stop") or None,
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
                    )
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
                elif path == "/api/token_rotate":
                    new_tok = ensure_token(mgr, secrets.token_hex(18))
                    with token_lock:
                        token_box[0] = new_tok
                    self._send({"ok": True, "token": new_tok})
                elif path == "/api/stop":
                    self._send({"ok": True})
                    threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
                else:
                    self._send({"ok": False, "error": "not found"}, 404)
            except (_BadRequest, ValueError, TypeError) as e:
                self._send({"ok": False, "error": str(e)}, 400)
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            except Exception as e:  # noqa
                self._send({"ok": False, "error": str(e)}, 500)

    return Handler


def _shutdown(server):
    server.shutdown()
