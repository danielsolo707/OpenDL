"""Headless HTTP JSON daemon with bearer token (Surge + aria2 RPC style)."""
from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import __version__
from .core import DownloadManager

_TOKEN_FILE = "opendl.token"


def _token_path(mgr: DownloadManager) -> str:
    import os
    return os.path.join(mgr.download_dir, _TOKEN_FILE)


def ensure_token(mgr: DownloadManager, token: str | None = None) -> str:
    import os
    path = _token_path(mgr)
    if token:
        with open(path, "w", encoding="utf-8") as f:
            f.write(token)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return token
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    token = secrets.token_hex(18)
    with open(path, "w", encoding="utf-8") as f:
        f.write(token)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return token


def serve(mgr: DownloadManager, host: str = "127.0.0.1", port: int = 1700, token: str | None = None):
    token = ensure_token(mgr, token)
    print(f"OpenDL daemon listening on http://{host}:{port}  token={token}")
    print(f"token file: {_token_path(mgr)}")
    handler_cls = _make_handler(mgr, token)
    httpd = ThreadingHTTPServer((host, port), handler_cls)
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
            if auth == f"Bearer {token}":
                return True
            # also allow ?token=
            q = urlparse(self.path).query
            return f"token={token}" in q

        def _send_html(self, html: str, code=200):
            body = html.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", 0) or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode())
            except Exception:
                return {}

        def do_GET(self):
            path = urlparse(self.path).path
            if path in ("/", "/dashboard"):  # web dashboard loads without token; API calls use token
                from .webui import DASHBOARD_HTML
                self._send_html(DASHBOARD_HTML); return
            if not self._auth_ok():
                self._send({"ok": False, "error": "unauthorized"}, 401); return
            if path == "/metrics":
                s = mgr.stats()
                body = (f"opendl_total {s['total']}\nopendl_active {s['active']}\nopendl_queued {s['queued']}\n"
                        f"opendl_completed {s['completed']}\nopendl_failed {s['failed']}\nopendl_canceled {s['canceled']}\n"
                        f"opendl_downloading_bytes_per_second {s['downloading_bytes_per_sec']}\n").encode()
                self.send_response(200); self.send_header("Content-Type", "text/plain"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
            try:
                if path == "/api/version":
                    self._send({"ok": True, "version": __version__})
                elif path in ("/api/ls", "/api/list"):
                    self._send({"ok": True, "data": [j.to_dict() for j in mgr.list()]})
                elif path == "/api/status":
                    self._send({"ok": True, "data": mgr.stats()})
                elif path == "/api/events":
                    self._send({"ok": True, "data": mgr.store.list_events()})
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
                self._send({"ok": False, "error": "unauthorized"}, 401); return
            path = urlparse(self.path).path
            body = self._body()
            try:
                if path == "/api/add":
                    urls = body.get("urls") or ([body["url"]] if body.get("url") else [])
                    jobs = [mgr.add(u, queue=body.get("queue", "default"), priority=body.get("priority", 0),
                                    connections=body.get("connections"), speed_limit=body.get("speed_limit", 0),
                                    backend=body.get("backend"), checksum=body.get("checksum"),
                                    checksum_type=body.get("checksum_type", "sha256"),
                                    dest_dir=body.get("output")) for u in urls]
                    self._send({"ok": True, "data": [j.to_dict() for j in jobs]})
                elif path == "/api/pause":
                    self._send({"ok": mgr.pause(body["id"])})
                elif path == "/api/resume":
                    self._send({"ok": mgr.resume(body["id"])})
                elif path == "/api/cancel":
                    self._send({"ok": mgr.cancel(body["id"])})
                elif path == "/api/rm":
                    self._send({"ok": mgr.remove(body["id"], purge=body.get("purge", False))})
                elif path == "/api/limit":
                    self._send({"ok": mgr.set_limit(body["id"], int(body.get("bytes_per_sec", 0)))})
                elif path == "/api/refresh":
                    self._send({"ok": mgr.refresh(body["id"], body.get("url"))})
                elif path == "/api/queue_add":
                    from .model import Queue
                    mgr.add_queue(Queue(name=body["name"], concurrency=int(body.get("concurrency", 4)), speed_limit=int(body.get("speed_limit", 0))))
                    self._send({"ok": True})
                elif path == "/api/schedule":
                    from .model import Schedule
                    s = Schedule(**body); mgr.add_schedule(s); self._send({"ok": True, "data": s.to_dict()})
                elif path == "/api/stop":
                    self._send({"ok": True}); threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
                else:
                    self._send({"ok": False, "error": "not found"}, 404)
            except Exception as e:  # noqa
                self._send({"ok": False, "error": str(e)}, 500)

    return Handler


def _shutdown(server):
    server.shutdown()
