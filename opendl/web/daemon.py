"""Headless HTTP JSON daemon with bearer token (Surge + aria2 RPC style)."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import __version__
from ..core import DownloadManager, aria2c_available, ytdlp_available
from ..core.model import Queue, Schedule, Status

_TOKEN_FILE = "opendl.token"
MAX_BODY = 1024 * 1024  # 1 MiB is plenty for JSON commands


class _BadRequest(ValueError):
    pass


def _token_path(mgr: DownloadManager) -> str:
    base = os.path.dirname(os.path.abspath(mgr.db_path)) if getattr(mgr, "db_path", None) else mgr.download_dir
    return os.path.join(base, _TOKEN_FILE)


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
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return token
    existing = read_token(mgr)
    if existing:
        return existing
    token = secrets.token_hex(18)
    with open(path, "w", encoding="utf-8") as f:
        f.write(token)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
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
        try:
            if os.path.isfile(meta_path) and os.path.isdir(parts_dir):
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
                segs = meta.get("segments")
                if isinstance(segs, list) and segs:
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
    # Never print the secret itself; it lives in a 0600 file.
    print(f"OpenDL daemon listening on {scheme}://{host}:{port}")
    print(f"token file: {_token_path(mgr)}")
    handler_cls = _make_handler(mgr, token)
    httpd = ThreadingHTTPServer((host, port), handler_cls)
    if certfile:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile, keyfile or None)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        mgr.stop()
        httpd.server_close()


def _make_handler(mgr: DownloadManager, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _auth_ok(self) -> bool:
            auth = self.headers.get("Authorization", "")
            if hmac.compare_digest(auth, f"Bearer {token}"):
                return True
            q = parse_qs(urlparse(self.path).query)
            supplied = (q.get("token") or [""])[0]
            return bool(supplied) and hmac.compare_digest(supplied, token)

        def _security_headers(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")

        def _send_html(self, html: str, code=200):
            body = html.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _send(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)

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
            if path in ("/", "/dashboard"):
                from .dashboard import DASHBOARD_HTML
                self._send_html(DASHBOARD_HTML)
                return
            if not self._auth_ok():
                self._send({"ok": False, "error": "unauthorized"}, 401)
                return
            if path == "/metrics":
                s = mgr.stats()
                body = (
                    f"opendl_total {s['total']}\n"
                    f"opendl_active {s['active']}\n"
                    f"opendl_queued {s['queued']}\n"
                    f"opendl_paused {s.get('paused', 0)}\n"
                    f"opendl_completed {s['completed']}\n"
                    f"opendl_failed {s['failed']}\n"
                    f"opendl_canceled {s['canceled']}\n"
                    f"opendl_downloading_bytes_per_second {s['downloading_bytes_per_sec']}\n"
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self._security_headers()
                self.end_headers()
                self.wfile.write(body)
                return
            try:
                qs = parse_qs(parsed.query)
                if path == "/api/version":
                    self._send({"ok": True, "version": __version__})
                elif path == "/api/config":
                    cfg = mgr.get_config()
                    cfg["version"] = __version__
                    self._send({"ok": True, "data": cfg})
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

                    jobs = [
                        mgr.add(
                            u,
                            filename=body.get("filename"),
                            queue=str(body.get("queue", "default")),
                            priority=int(body.get("priority", 0)),
                            connections=int(body["connections"]) if body.get("connections") else None,
                            speed_limit=max(0, int(body.get("speed_limit", 0))),
                            backend=body.get("backend"),
                            checksum=body.get("checksum"),
                            checksum_type=str(body.get("checksum_type", "sha256")),
                            retries=max(0, int(body.get("retries", 3))),
                            category=body.get("category"),
                            dest_dir=body.get("output"),
                            mirrors=body.get("mirrors") if isinstance(body.get("mirrors"), list) else None,
                            meta=meta or None,
                        )
                        for u in urls
                    ]
                    self._send({"ok": True, "data": [j.to_dict() for j in jobs]})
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
                    self._send({"ok": mgr.set_limit(str(jid), int(body.get("bytes_per_sec", 0)))})
                elif path == "/api/concurrency":
                    n = mgr.set_max_concurrent(int(body.get("value", mgr.max_concurrent)))
                    self._send({"ok": True, "max_concurrent": n})
                elif path == "/api/refresh":
                    jid = body.get("id")
                    if not jid:
                        raise _BadRequest("id is required")
                    self._send({"ok": mgr.refresh(str(jid), body.get("url"))})
                elif path == "/api/queue_add":
                    name = body.get("name")
                    if not name:
                        raise _BadRequest("name is required")
                    mgr.add_queue(Queue(
                        name=str(name),
                        concurrency=max(1, int(body.get("concurrency", 4))),
                        priority=int(body.get("priority", 0)),
                        speed_limit=max(0, int(body.get("speed_limit", 0))),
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
                    limits = mgr.set_domain_limit(str(dom), int(body.get("rate", 0)))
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
                elif path == "/api/stop":
                    self._send({"ok": True})
                    threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
                else:
                    self._send({"ok": False, "error": "not found"}, 404)
            except (_BadRequest, ValueError, TypeError) as e:
                self._send({"ok": False, "error": str(e)}, 400)
            except Exception as e:  # noqa
                self._send({"ok": False, "error": str(e)}, 500)

    return Handler


def _shutdown(server):
    server.shutdown()
