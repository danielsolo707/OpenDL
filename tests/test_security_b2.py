"""Regression tests for B2: daemon trust boundary, cookie auth, TLS non-loopback guard, meta allowlist, exec gating."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from opendl.core import DownloadManager
from opendl.core.net import urlopen_safe
from opendl.web.daemon import _make_handler, serve
from opendl.web.dashboard import render_dashboard


class TestB2DaemonTrustBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-b2-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dl = os.path.join(self.tmp, "dl")
        os.makedirs(self.dl, exist_ok=True)
        self.mgr = DownloadManager(download_dir=self.dl, db_path=os.path.join(self.tmp, "b2.db"))
        self.addCleanup(self.mgr.store.close)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.mgr, "tok-b2-secret"))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.port}"

    def _req(self, path: str, body: dict | None = None, headers: dict | None = None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=raw,
            headers=h,
            method="POST" if body is not None else "GET",
        )
        with urlopen_safe(req, timeout=5) as r:
            return r.status, dict(r.headers.items()), json.loads(r.read().decode("utf-8"))

    def test_token_in_query_string_is_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urlopen_safe(f"{self.base}/api/version?token=tok-b2-secret", timeout=5)
        self.assertEqual(ctx.exception.code, 401)

        req = urllib.request.Request(
            f"{self.base}/api/pause_all?token=tok-b2-secret",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urlopen_safe(req, timeout=5)
        self.assertEqual(ctx2.exception.code, 401)

    def test_dashboard_does_not_use_localstorage_or_query_token_and_warns_about_control(self):
        html = render_dashboard("test-nonce")
        self.assertNotIn("localStorage.getItem('opendl_token')", html)
        self.assertNotIn("localStorage.setItem('opendl_token'", html)
        self.assertNotIn("searchParams.get('token')", html)
        self.assertNotIn("new URLSearchParams(location.search).get('token')", html)
        self.assertIn("/api/auth/login", html)
        self.assertIn("shell-level control", html.lower())

    def test_httponly_samesite_cookie_login_csrf_and_logout_flow(self):
        # Login sets HttpOnly; SameSite=Strict cookie
        st, hdrs, res = self._req("/api/auth/login", {"token": "tok-b2-secret"})
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        sc = hdrs.get("Set-Cookie") or hdrs.get("set-cookie") or ""
        self.assertIn("opendl_session=", sc)
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        cookie_pair = sc.split(";", 1)[0]

        # GET works with session cookie
        st2, _h2, ver = self._req("/api/version", headers={"Cookie": cookie_pair})
        self.assertEqual(st2, 200)
        self.assertTrue(ver["ok"])

        # Cookie-authenticated POST without CSRF header must be rejected (403)
        with self.assertRaises(urllib.error.HTTPError) as csrf_err:
            self._req("/api/pause_all", {}, headers={"Cookie": cookie_pair})
        self.assertEqual(csrf_err.exception.code, 403)

        # Cookie-authenticated POST WITH X-OpenDL-CSRF: 1 succeeds
        st3, _h3, r3 = self._req("/api/pause_all", {}, headers={"Cookie": cookie_pair, "X-OpenDL-CSRF": "1"})
        self.assertEqual(st3, 200)
        self.assertTrue(r3["ok"])

        # Logout invalidates session
        st4, _h4, r4 = self._req("/api/auth/logout", {}, headers={"Cookie": cookie_pair, "X-OpenDL-CSRF": "1"})
        self.assertEqual(st4, 200)
        self.assertTrue(r4["ok"])
        with self.assertRaises(urllib.error.HTTPError) as after_logout:
            self._req("/api/version", headers={"Cookie": cookie_pair})
        self.assertEqual(after_logout.exception.code, 401)

    def test_non_loopback_bind_refused_without_tls_and_explicit_opt_in(self):
        for host in ("0.0.0.0", "::", "192.168.1.10", "example.com"):
            with self.assertRaises(ValueError, msg=f"allowed plain HTTP bind on {host}"):
                serve(self.mgr, host=host, port=0, token="tok-b2-secret")
            with self.assertRaises(ValueError, msg=f"allowed non-loopback without TLS even with allow_remote on {host}"):
                serve(self.mgr, host=host, port=0, token="tok-b2-secret", allow_remote=True)
            with self.assertRaises(ValueError, msg=f"allowed non-loopback with TLS but without allow_remote on {host}"):
                serve(self.mgr, host=host, port=0, token="tok-b2-secret", certfile="dummy.pem")

    def test_meta_allowlist_and_exec_capability_gating(self):
        auth = {"Authorization": "Bearer tok-b2-secret"}

        # Arbitrary / unknown meta keys rejected (400)
        with self.assertRaises(urllib.error.HTTPError) as e1:
            self._req("/api/add", {"url": "https://example.com/a.bin", "meta": {"evil_key": "boom"}}, headers=auth)
        self.assertEqual(e1.exception.code, 400)

        # Spoofing post_process.hook inside meta rejected (400)
        with self.assertRaises(urllib.error.HTTPError) as e2:
            self._req(
                "/api/add",
                {"url": "https://example.com/a.bin", "meta": {"post_process": {"hook": "calc.exe"}}},
                headers=auth,
            )
        self.assertEqual(e2.exception.code, 400)

        # Raw aria2_args blocked by default (403)
        with self.assertRaises(urllib.error.HTTPError) as e3:
            self._req(
                "/api/add",
                {"url": "https://example.com/a.bin", "aria2_args": ["--on-download-complete=/bin/sh"]},
                headers=auth,
            )
        self.assertEqual(e3.exception.code, 403)

        # Queue shell hooks blocked by default (403)
        with self.assertRaises(urllib.error.HTTPError) as e4:
            self._req(
                "/api/queue_add",
                {"name": "hooked", "concurrency": 2, "on_success": "echo pwned"},
                headers=auth,
            )
        self.assertEqual(e4.exception.code, 403)

        # Explicit opt-in handler allows queue hooks and aria2_args
        httpd_exec = ThreadingHTTPServer(
            ("127.0.0.1", 0), _make_handler(self.mgr, "tok-exec", allow_exec_hooks=True)
        )
        port_exec = httpd_exec.server_address[1]
        threading.Thread(target=httpd_exec.serve_forever, daemon=True).start()
        self.addCleanup(httpd_exec.server_close)
        self.addCleanup(httpd_exec.shutdown)
        req_q = urllib.request.Request(
            f"http://127.0.0.1:{port_exec}/api/queue_add",
            data=json.dumps({"name": "hooked_ok", "concurrency": 2, "on_success": "echo ok"}).encode(),
            headers={"Authorization": "Bearer tok-exec", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen_safe(req_q, timeout=5) as r_ok:
            self.assertEqual(r_ok.status, 200)


if __name__ == "__main__":
    unittest.main()
