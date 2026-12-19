"""Tests for FDM-inspired Tier 2 upgrades:
- Traffic Usage Profiles & 1-click Snail Mode (restoring prior mode & limit)
- Cross-platform OS Sleep Prevention (off / active / non_resumable)
- Browser-fidelity Sec-Fetch-* header derivation & POST download support
- Pre-download disk space & writability guard + late Content-Disposition duplicate detection
"""
from __future__ import annotations

import http.server
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from opendl.core.errors import DownloadError
from opendl.core.fsutil import check_disk_space_and_writable
from opendl.core.manager import DownloadManager
from opendl.core.model import Status
from opendl.core.power import SleepInhibitor
from opendl.core.probe import build_browser_headers
from opendl.engine.http import HttpEngine


class _Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-tier2-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestTrafficProfilesAndSnailMode(_Temp):
    def test_snail_mode_toggle_remembers_and_restores_previous_mode_and_limit(self):
        mgr = DownloadManager(
            download_dir=self.tmp,
            db_path=os.path.join(self.tmp, "opendl-t2-snail.db"),
            auto_categorize=False,
        )
        try:
            # Start in custom/high mode with explicit 1 MiB/s limit
            mgr.update_config(speed_limit=1048576, max_connections_per_host=8)
            cfg0 = mgr.get_config()
            self.assertEqual(cfg0["traffic_mode"], "high")
            self.assertFalse(cfg0["snail_mode"])

            # Enable Snail Mode (default 50 KiB/s = 51200)
            cfg_snail = mgr.toggle_snail_mode(True)
            self.assertEqual(cfg_snail["traffic_mode"], "snail")
            self.assertTrue(cfg_snail["snail_mode"])
            self.assertEqual(cfg_snail["speed_limit"], 51200)
            self.assertEqual(mgr._global_limiter.rate, 51200)
            self.assertLessEqual(mgr.connection_governor.max_per_host, 2)

            # Toggle Snail Mode OFF -> restores exact prior mode + speed limit + per-host cap!
            cfg_restored = mgr.toggle_snail_mode(False)
            self.assertEqual(cfg_restored["traffic_mode"], "high")
            self.assertFalse(cfg_restored["snail_mode"])
            self.assertEqual(cfg_restored["speed_limit"], 1048576)
            self.assertEqual(mgr._global_limiter.rate, 1048576)
            self.assertEqual(mgr.connection_governor.max_per_host, 8)

            # Switch to medium then toggle snail on/off -> restores medium!
            mgr.set_traffic_mode("medium")
            self.assertEqual(mgr.get_config()["traffic_mode"], "medium")
            mgr.toggle_snail_mode()
            self.assertTrue(mgr.get_config()["snail_mode"])
            mgr.toggle_snail_mode()
            self.assertEqual(mgr.get_config()["traffic_mode"], "medium")
            self.assertFalse(mgr.get_config()["snail_mode"])
        finally:
            mgr.store.close()


class TestSleepInhibitor(_Temp):
    def test_sleep_inhibitor_modes_and_idempotent_acquire_release(self):
        calls: list[str] = []

        class FakeBackend:
            def acquire(self) -> None:
                calls.append("acquire")

            def release(self) -> None:
                calls.append("release")

        inh = SleepInhibitor(backend=FakeBackend())
        self.assertFalse(inh.active)
        # Mode off never inhibits
        inh.update(mode="off", active_count=2, non_resumable_count=1)
        self.assertFalse(inh.active)
        self.assertEqual(calls, [])

        # Mode non_resumable only inhibits when non_resumable_count > 0
        inh.update(mode="non_resumable", active_count=2, non_resumable_count=0)
        self.assertFalse(inh.active)
        inh.update(mode="non_resumable", active_count=2, non_resumable_count=1)
        self.assertTrue(inh.active)
        self.assertEqual(calls, ["acquire"])
        # Calling again while active is idempotent
        inh.update(mode="non_resumable", active_count=1, non_resumable_count=1)
        self.assertEqual(calls, ["acquire"])
        # Dropping non_resumable_count to 0 releases
        inh.update(mode="non_resumable", active_count=1, non_resumable_count=0)
        self.assertFalse(inh.active)
        self.assertEqual(calls, ["acquire", "release"])

        # Mode active inhibits whenever active_count > 0
        inh.update(mode="active", active_count=1, non_resumable_count=0)
        self.assertTrue(inh.active)
        inh.release()
        self.assertFalse(inh.active)
        self.assertEqual(calls, ["acquire", "release", "acquire", "release"])


class TestBrowserHeadersAndPostDownload(_Temp):
    def test_build_browser_headers_derives_sec_fetch_site(self):
        h_none = build_browser_headers("https://cdn.example.com/file.bin")
        self.assertEqual(h_none["Sec-Fetch-Site"], "none")
        self.assertEqual(h_none["Sec-Fetch-Mode"], "navigate")
        self.assertEqual(h_none["Sec-Fetch-Dest"], "document")

        h_same_orig = build_browser_headers(
            "https://cdn.example.com/file.bin",
            referer="https://cdn.example.com/downloads",
        )
        self.assertEqual(h_same_orig["Sec-Fetch-Site"], "same-origin")
        self.assertEqual(h_same_orig["Referer"], "https://cdn.example.com/downloads")

        h_same_site = build_browser_headers(
            "https://dl.example.com/file.bin",
            referer="https://www.example.com/page",
        )
        self.assertEqual(h_same_site["Sec-Fetch-Site"], "same-site")

        h_cross = build_browser_headers(
            "https://storage.other.org/file.bin",
            referer="https://www.example.com/page",
        )
        self.assertEqual(h_cross["Sec-Fetch-Site"], "cross-site")

    def test_post_download_sends_body_and_browser_headers(self):
        seen: dict = {}

        class PostHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length)
                seen["method"] = "POST"
                seen["body"] = body
                seen["sec_fetch_site"] = self.headers.get("Sec-Fetch-Site")
                seen["content_type"] = self.headers.get("Content-Type")
                out = b"EXPORT:" + body
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.send_header("Content-Disposition", 'attachment; filename="report.csv"')
                self.end_headers()
                self.wfile.write(out)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PostHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            host, port = srv.server_address
            dest = os.path.join(self.tmp, "report.csv")
            out = HttpEngine().download(
                f"http://{host}:{port}/export",
                dest,
                method="POST",
                post_data="token=abc123&fmt=csv",
                headers={"Referer": f"http://{host}:{port}/ui"},
                browser_headers=True,
                connections=1,
            )
            self.assertEqual(out, dest)
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), b"EXPORT:token=abc123&fmt=csv")
            self.assertEqual(seen["method"], "POST")
            self.assertEqual(seen["body"], b"token=abc123&fmt=csv")
            self.assertEqual(seen["sec_fetch_site"], "same-origin")
            self.assertIn("application/x-www-form-urlencoded", seen["content_type"])
        finally:
            srv.shutdown()
            srv.server_close()


class TestDiskSpaceGuardAndLateDuplicate(_Temp):
    def test_disk_space_guard_rejects_impossible_size(self):
        ok, msg = check_disk_space_and_writable(self.tmp, required_bytes=10**18)
        self.assertFalse(ok)
        self.assertIn("insufficient disk space", (msg or "").lower())

        ok2, msg2 = check_disk_space_and_writable(self.tmp, required_bytes=1024)
        self.assertTrue(ok2)
        self.assertIsNone(msg2)

    def test_http_engine_fails_fast_when_disk_space_insufficient(self):
        payload = b"x" * 16384

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a):
                pass
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            host, port = srv.server_address
            dest = os.path.join(self.tmp, "big.bin")
            fake_usage = shutil._ntuple_diskusage(total=1000, used=990, free=10)
            with mock.patch("opendl.core.fsutil.shutil.disk_usage", return_value=fake_usage):
                with self.assertRaises(DownloadError) as ctx:
                    HttpEngine().download(f"http://{host}:{port}/big.bin", dest, connections=2)
            self.assertIn("insufficient disk space", str(ctx.exception).lower())
            self.assertFalse(os.path.exists(dest + ".part"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_late_content_disposition_duplicate_skip_policy(self):
        payload = b"unique-archive-content-0123456789"
        get_count = [0]

        class CdHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a):
                pass
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Disposition", 'attachment; filename="real-release.tar.gz"')
                self.end_headers()
            def do_GET(self):
                get_count[0] += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Disposition", 'attachment; filename="real-release.tar.gz"')
                self.end_headers()
                self.wfile.write(payload)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CdHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            host, port = srv.server_address
            # Pre-existing completed file with the resolved Content-Disposition filename
            existing_path = os.path.join(self.tmp, "real-release.tar.gz")
            with open(existing_path, "wb") as f:
                f.write(payload)

            mgr = DownloadManager(
                download_dir=self.tmp,
                db_path=os.path.join(self.tmp, "opendl-t2-dup.db"),
                auto_categorize=False,
                duplicate_policy="skip",
            )
            mgr.start()
            try:
                # Different URL path (/dl?id=999), so URL-based duplicate check cannot see it yet;
                # only after probe reads Content-Disposition does it resolve to real-release.tar.gz!
                j = mgr.add(f"http://{host}:{port}/dl?id=999")
                self.assertTrue(mgr.wait([j.id], timeout=10))
                res = mgr.get(j.id)
                assert res is not None
                self.assertEqual(res.status, Status.COMPLETED)
                self.assertEqual(os.path.basename(res.dest), "real-release.tar.gz")
                self.assertEqual(get_count[0], 0)
            finally:
                mgr.stop()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_daemon_snail_api_and_dashboard_button_and_cli_snail(self):
        import io
        import json
        import urllib.request
        from contextlib import redirect_stdout
        from opendl.cli import main as cli_main
        from opendl.web.daemon import _make_handler
        from opendl.web.dashboard import render_dashboard

        html = render_dashboard()
        self.assertIn('id="snailModeBtn"', html)
        self.assertIn("/api/snail", html)

        # CLI snail on -> off round-trip
        db = os.path.join(self.tmp, "cli.db")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--download-dir", self.tmp, "--db", db, "snail", "on"])
        self.assertEqual(rc, 0)
        out_on = json.loads(buf.getvalue())
        self.assertTrue(out_on["snail_mode"])
        self.assertEqual(out_on["traffic_mode"], "snail")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli_main(["--download-dir", self.tmp, "--db", db, "snail", "off"])
        self.assertEqual(rc2, 0)
        out_off = json.loads(buf2.getvalue())
        self.assertFalse(out_off["snail_mode"])

        # Daemon /api/snail endpoint
        mgr = DownloadManager(
            download_dir=self.tmp,
            db_path=os.path.join(self.tmp, "opendl-t2-api.db"),
            auto_categorize=False,
        )
        mgr.start()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "snail-tok"))
        st = threading.Thread(target=srv.serve_forever, daemon=True)
        st.start()
        try:
            port = srv.server_address[1]
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/snail",
                data=b"{}",
                headers={"Authorization": "Bearer snail-tok", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                res = json.loads(r.read().decode("utf-8"))
            self.assertTrue(res["ok"])
            self.assertTrue(res["data"]["snail_mode"])
        finally:
            srv.shutdown()
            srv.server_close()
            mgr.stop()


if __name__ == "__main__":
    unittest.main()
