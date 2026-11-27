"""Local Range-capable HTTP server for tests."""
from __future__ import annotations

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    root = "."

    def log_message(self, *a):
        pass

    def _file(self):
        path = self.root + self.path.split("?", 1)[0].split("#", 1)[0]
        path = os.path.normpath(path).replace("\\", "/")
        # prevent escape
        if not os.path.abspath(path).startswith(os.path.abspath(self.root)):
            return None
        if os.path.isdir(path):
            return None
        return path if os.path.exists(path) else None

    def do_HEAD(self):
        f = self._file()
        if not f:
            self.send_response(404); self.end_headers(); return
        size = os.path.getsize(f)
        self.send_response(200)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(f)}"')
        self.end_headers()

    def do_GET(self):
        f = self._file()
        if not f:
            self.send_response(404); self.end_headers(); return
        size = os.path.getsize(f)
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            spec = rng[len("bytes="):].split(",", 1)[0]
            a, _, b = spec.partition("-")
            try:
                start = int(a) if a else 0
                end = int(b) if b else size - 1
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers(); return
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            with open(f, "rb") as fp:
                fp.seek(start)
                remaining = length
                while remaining > 0:
                    data = fp.read(min(65536, remaining))
                    if not data:
                        break
                    self.wfile.write(data); remaining -= len(data)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            with open(f, "rb") as fp:
                for block in iter(lambda: fp.read(65536), b""):
                    self.wfile.write(block)


def start_server(root: str, port: int = 0):
    handler = type("H", (_Handler,), {"root": os.path.abspath(root)})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]
