"""Regression tests covering manager, engine, CLI, daemon, TUI, and safety fixes."""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import inspect
import io
import json
import os
import shutil
import socket
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from opendl.core import DownloadManager
from opendl.engine.http import DownloadError, HttpEngine, _retry_delay, validate_checksum_type
from opendl.core.model import Job, Schedule, Status
from opendl.core.probe import probe
from opendl.core.scheduler import should_fire
from opendl.core.store import Store

try:
    import rich  # noqa: F401

    _HAS_RICH = True
except ImportError:
    _HAS_RICH = False


def _serve(handler_cls):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


class _Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-reg-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class TestEngineSignatures(unittest.TestCase):
    """P0-1: the manager always passes redirect_guard/domain_limiter/auth/limiter."""

    def test_all_engines_accept_manager_kwargs(self):
        from opendl.engine.aria2 import Aria2Engine
        from opendl.engine.qbittorrent import QBittorrentEngine
        from opendl.engine.ytdlp import YtDlpEngine

        for cls in (HttpEngine, Aria2Engine, YtDlpEngine, QBittorrentEngine):
            params = inspect.signature(cls.download).parameters
            for name in ("redirect_guard", "domain_limiter", "auth", "limiter"):
                self.assertIn(name, params, f"{cls.__name__} missing {name}")

    def test_unsupported_checksum_type_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_checksum_type("sha3-256")

    def test_aria2_accepts_explicit_torrent_args(self):
        from opendl.engine.aria2 import Aria2Engine
        self.assertIn("aria2_args", inspect.signature(Aria2Engine.download).parameters)


class TestHttpResume(_Temp):
    """P0-2: retries must resume, not append duplicate bytes."""

    def test_retry_resumes_without_duplicating_bytes(self):
        data = os.urandom(200_000)

        class H(BaseHTTPRequestHandler):
            dropped = False

            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng:
                    start = int(rng.split("=", 1)[1].split("-", 1)[0])
                    body = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                else:
                    body = data
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                if not H.dropped:
                    H.dropped = True
                    self.wfile.write(body[: len(body) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(body)

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        dest = os.path.join(self.tmp, "data.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/data.bin", dest,
                              connections=1, retries=3)
        with open(dest, "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(),
                             hashlib.sha256(data).hexdigest())
        self.assertFalse(os.path.exists(dest + ".part"))
        self.assertFalse(os.path.exists(dest + ".opendl"))

    def test_wrong_content_range_is_not_accepted(self):
        data = os.urandom(120_000)

        class H(BaseHTTPRequestHandler):
            wrong_once = False

            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng:
                    start = int(rng.split("=", 1)[1].split("-", 1)[0])
                    body = data[start:]
                    if not H.wrong_once:
                        H.wrong_once = True
                        # Lie about the offset: appending this would corrupt the file.
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes 0-{len(data)-1}/{len(data)}")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        dest = os.path.join(self.tmp, "range.bin")
        # Simulate a previous partial download with valid resume metadata.
        with open(dest + ".part", "wb") as f:
            f.write(data[:1000])
        with open(dest + ".opendl", "w") as f:
            json.dump({"url": f"http://127.0.0.1:{port}/range.bin",
                       "total": len(data), "etag": None}, f)
        HttpEngine().download(f"http://127.0.0.1:{port}/range.bin", dest,
                              connections=1, retries=3)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)


class TestProbe(_Temp):
    """P1-13: `Content-Range: bytes 0-0/*` must not become size=1."""

    def test_unknown_total_star(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                self.send_response(206)
                self.send_header("Content-Range", "bytes 0-0/*")
                self.send_header("Content-Length", "1")
                self.end_headers()
                self.wfile.write(b"x")

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        info = probe(f"http://127.0.0.1:{port}/x")
        self.assertLess(info.size, 0)
        self.assertTrue(info.supports_ranges)


class TestStoreClaims(_Temp):
    """P0-5/P0-6: one job may only be claimed by one live worker."""

    def test_claim_is_atomic_and_owner_aware(self):
        store = Store(os.path.join(self.tmp, "t.db"))
        self.addCleanup(store.close)
        job = Job(url="http://example.invalid/x", dest=os.path.join(self.tmp, "x"), status=Status.QUEUED)
        store.upsert_job(job)
        self.assertTrue(store.claim_job(job.id, "worker-a"))
        self.assertFalse(store.claim_job(job.id, "worker-b"))
        self.assertFalse(store.claim_job(job.id, "worker-a"))  # never re-claim own live job
        # A stale heartbeat owned by another worker may be recovered.
        store.db.execute("UPDATE jobs SET heartbeat=0 WHERE id=?", (job.id,))
        store.db.commit()
        self.assertTrue(store.claim_job(job.id, "worker-b"))

    def test_progress_does_not_resurrect_paused_job(self):
        store = Store(os.path.join(self.tmp, "t.db"))
        self.addCleanup(store.close)
        job = Job(url="http://example.invalid/x", dest=os.path.join(self.tmp, "x"), status=Status.QUEUED)
        store.upsert_job(job)
        self.assertTrue(store.claim_job(job.id, "w"))
        self.assertTrue(store.set_job_status(job.id, Status.PAUSED, only_if=(Status.ACTIVE,)))
        self.assertFalse(store.update_progress(job.id, 10, 100, 1.0, "w"))
        self.assertEqual(store.get_job(job.id).status, Status.PAUSED)


class TestManagerRegressions(_Temp):
    """P0-3/P0-4/P0-7/P1-21/P1-25."""

    def _mgr(self):
        mgr = DownloadManager(download_dir=os.path.join(self.tmp, "dl"),
                              db_path=os.path.join(self.tmp, "t.db"))
        self.addCleanup(mgr.store.close)
        return mgr

    def test_duplicate_names_get_unique_destinations(self):
        src = os.path.join(self.tmp, "same.bin")
        with open(src, "wb") as f:
            f.write(b"same")
        mgr = self._mgr()
        j1 = mgr.add(src)
        j2 = mgr.add(src)
        self.assertNotEqual(os.path.normcase(j1.dest), os.path.normcase(j2.dest))
        self.assertTrue(os.path.exists(j1.dest))
        self.assertTrue(os.path.exists(j2.dest))

    def test_pause_completed_is_rejected(self):
        src = os.path.join(self.tmp, "done.bin")
        with open(src, "wb") as f:
            f.write(b"done")
        mgr = self._mgr()
        job = mgr.add(src)
        self.assertEqual(job.status, Status.COMPLETED)
        self.assertFalse(mgr.pause(job.id))
        self.assertEqual(mgr.get(job.id).status, Status.COMPLETED)

    def test_wait_does_not_hang_on_paused(self):
        mgr = self._mgr()
        job = Job(url="http://example.invalid/never", dest=os.path.join(self.tmp, "dl", "never"),
                  status=Status.PAUSED)
        mgr.store.upsert_job(job)
        started = time.time()
        self.assertFalse(mgr.wait([job.id], timeout=5))
        self.assertLess(time.time() - started, 3.0)

    def test_saved_settings_survive_none_defaults(self):
        """Explicit None (e.g. MCP without flags) must not reset persisted settings."""
        dl = os.path.join(self.tmp, "dl")
        db = os.path.join(self.tmp, "settings.db")
        m1 = DownloadManager(download_dir=dl, db_path=db)
        try:
            m1.set_max_concurrent(7)
            m1.update_config(default_connections=9)
        finally:
            m1.store.close()
        m2 = DownloadManager(download_dir=dl, db_path=db, max_concurrent=None, default_connections=None)
        try:
            self.assertEqual(m2.max_concurrent, 7)
            self.assertEqual(m2.default_connections, 9)
        finally:
            m2.store.close()

    def test_wait_unknown_id_returns_false(self):
        mgr = self._mgr()
        started = time.time()
        self.assertFalse(mgr.wait(["does-not-exist"], timeout=5))
        self.assertLess(time.time() - started, 2.0)

    def test_set_limit_does_not_resurrect_canceled_job(self):
        mgr = self._mgr()
        job = Job(url="http://example.invalid/x", dest=os.path.join(self.tmp, "dl", "x.bin"),
                  status=Status.ACTIVE)
        mgr.store.upsert_job(job)
        mgr.store.set_job_status(job.id, Status.CANCELED, error="canceled")
        self.assertTrue(mgr.set_limit(job.id, 1234))
        cur = mgr.get(job.id)
        self.assertEqual(cur.status, Status.CANCELED)
        self.assertEqual(cur.speed_limit, 1234)

    def test_refresh_only_requeues_terminal_jobs(self):
        mgr = self._mgr()
        active = Job(url="http://example.invalid/a", dest=os.path.join(self.tmp, "dl", "a.bin"),
                     status=Status.ACTIVE)
        paused = Job(url="http://example.invalid/b", dest=os.path.join(self.tmp, "dl", "b.bin"),
                     status=Status.PAUSED, error="boom")
        for j in (active, paused):
            mgr.store.upsert_job(j)
        self.assertTrue(mgr.refresh(active.id))
        self.assertEqual(mgr.get(active.id).status, Status.ACTIVE)
        self.assertTrue(mgr.refresh(paused.id))
        cur = mgr.get(paused.id)
        self.assertEqual(cur.status, Status.QUEUED)
        self.assertIsNone(cur.error)

    def test_engine_return_path_is_used(self):
        class FakeEngine:
            name = "fake"

            def download(self, url, dest, **kw):
                real = dest + ".webm"
                with open(real, "wb") as f:
                    f.write(b"video")
                return real

        mgr = self._mgr()
        mgr._pick_engine = lambda job: FakeEngine()
        job = mgr.add("http://example.invalid/video", dest_dir=os.path.join(self.tmp, "dl"),
                      filename="video.mp4")
        self.assertTrue(mgr.store.claim_job(job.id, mgr.worker_id))
        mgr._run_job(job.id, already_claimed=True)
        got = mgr.get(job.id)
        self.assertEqual(got.status, Status.COMPLETED)
        self.assertTrue(got.dest.endswith(".webm"))
        self.assertTrue(os.path.exists(got.dest))

    def test_remove_keeps_file_unless_purged(self):
        src = os.path.join(self.tmp, "keep.bin")
        with open(src, "wb") as f:
            f.write(b"keep")
        mgr = self._mgr()
        job = mgr.add(src)
        self.assertTrue(os.path.exists(job.dest))
        self.assertTrue(mgr.remove(job.id, purge=False))
        self.assertTrue(os.path.exists(job.dest))
        job2 = mgr.add(src)
        self.assertTrue(mgr.remove(job2.id, purge=True))
        self.assertFalse(os.path.exists(job2.dest))

    def test_manager_aria2_backend(self):
        from opendl.core import aria2c_available
        if not aria2c_available():
            self.skipTest("aria2c not installed")
        from tests.rangeserver import start_server
        www = os.path.join(self.tmp, "www")
        os.makedirs(www)
        data = os.urandom(40_000)
        with open(os.path.join(www, "a.bin"), "wb") as f:
            f.write(data)
        httpd, port = start_server(www)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        mgr = self._mgr()
        dest = mgr.fetch(f"http://127.0.0.1:{port}/a.bin",
                         dest_dir=os.path.join(self.tmp, "dl"), backend="aria2")
        self.assertTrue(os.path.exists(dest))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)

    def test_manager_ytdlp_backend(self):
        from opendl.core import ytdlp_available
        if not ytdlp_available():
            self.skipTest("yt-dlp not installed")
        from tests.rangeserver import start_server
        www = os.path.join(self.tmp, "www")
        os.makedirs(www)
        data = os.urandom(20_000)
        with open(os.path.join(www, "v.mp4"), "wb") as f:
            f.write(data)
        httpd, port = start_server(www)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        mgr = self._mgr()
        dest = mgr.fetch(f"http://127.0.0.1:{port}/v.mp4",
                         dest_dir=os.path.join(self.tmp, "dl"), backend="ytdlp")
        self.assertTrue(os.path.exists(dest))
        self.assertGreater(os.path.getsize(dest), 0)


class TestSchedulerRegressions(unittest.TestCase):
    """P1-15/P1-16/P1-17."""

    def test_at_hhmm_is_one_shot_and_persisted(self):
        s = Schedule(kind="at", at="10:00", tz="UTC")
        now = datetime.datetime(2026, 1, 1, 10, 0, tzinfo=datetime.timezone.utc)
        self.assertTrue(should_fire(s, now, 0.0))
        self.assertFalse(should_fire(s, now, now.timestamp()))

    def test_daily_uses_persisted_last_fired(self):
        s = Schedule(kind="daily", at="02:00", tz="UTC")
        now = datetime.datetime(2026, 1, 2, 3, 0, tzinfo=datetime.timezone.utc)
        key = now.replace(hour=2, minute=0, second=0, microsecond=0).timestamp()
        self.assertTrue(should_fire(s, now, 0.0))
        self.assertFalse(should_fire(s, now, key + 1))


class TestSecurityRegressions(_Temp):
    """P0-8/P0-9/P0-10/P1-32/P2-50."""

    def test_tar_hardlink_is_rejected(self):
        from opendl.extras import extract_archive
        path = os.path.join(self.tmp, "evil.tar")
        with tarfile.open(path, "w") as t:
            info = tarfile.TarInfo("link")
            info.type = tarfile.LNKTYPE
            info.linkname = "../outside"
            t.addfile(info)
        with self.assertRaises(ValueError):
            extract_archive(path, os.path.join(self.tmp, "out"))

    def test_safe_output_path_blocks_symlink_escape(self):
        from opendl.mcp.safety import UnsafePath, safe_output_path
        root = os.path.join(self.tmp, "root")
        os.makedirs(root)
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "w") as f:
            f.write("secret")
        link = os.path.join(root, "link.txt")
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        with self.assertRaises(UnsafePath):
            safe_output_path(root, "link.txt")

    def test_daemon_token_query_is_exact(self):
        from http.server import ThreadingHTTPServer
        from opendl.web.daemon import _make_handler
        mgr = DownloadManager(download_dir=os.path.join(self.tmp, "dl"),
                              db_path=os.path.join(self.tmp, "t.db"))
        self.addCleanup(mgr.store.close)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "tok"))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        port = httpd.server_address[1]

        def code(path, headers=None):
            from opendl.core.net import urlopen_safe
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
            try:
                with urlopen_safe(req, timeout=5) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code

        self.assertEqual(code("/api/status?token=tokX"), 401)
        # B2: query-string token authentication is refused even for the exact token.
        self.assertEqual(code("/api/status?token=tok"), 401)
        self.assertEqual(code("/api/status", {"Authorization": "Bearer tok"}), 200)


class TestCliRegressions(_Temp):
    """P1-18/P1-19/P1-20/P1-33."""

    def test_fetch_accepts_output_after_subcommand(self):
        from tests.rangeserver import start_server
        from opendl.cli import main
        www = os.path.join(self.tmp, "www")
        os.makedirs(www)
        with open(os.path.join(www, "f.bin"), "wb") as f:
            f.write(b"cli-data")
        httpd, port = start_server(www)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        out = os.path.join(self.tmp, "out")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([
                "--db", os.path.join(self.tmp, "fetch-cli.db"),
                "-o", out, "fetch", f"http://127.0.0.1:{port}/f.bin", "-o", out,
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(out, "f.bin")))

    def test_global_checksum_and_retries_before_subcommand(self):
        from tests.rangeserver import start_server
        from opendl.cli import main
        www = os.path.join(self.tmp, "www")
        os.makedirs(www)
        data = b"global-flags"
        with open(os.path.join(www, "g.bin"), "wb") as f:
            f.write(data)
        httpd, port = start_server(www)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        out = os.path.join(self.tmp, "out")
        db = os.path.join(self.tmp, "g.db")
        sha = hashlib.sha256(data).hexdigest()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--db", db, "--checksum", sha, "--retries", "7",
                       "fetch", f"http://127.0.0.1:{port}/g.bin", "-o", out])
        self.assertEqual(rc, 0, buf.getvalue())
        store = Store(db)
        self.addCleanup(store.close)
        jobs = store.list_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].retries, 7)
        self.assertEqual(jobs[0].checksum, sha)

    def test_service_install_writes_a_file(self):
        from opendl.cli import main
        out = os.path.join(self.tmp, "svc")
        os.makedirs(out)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["-o", out, "service", "--install", "--dest-dir", out, "--token", "T0K"])
        self.assertEqual(rc, 0)
        expected = "opendl-install.cmd" if os.name == "nt" else "opendl.service"
        self.assertTrue(os.path.exists(os.path.join(out, expected)))

    def test_connect_tunnel_flags(self):
        from opendl.cli import main
        out = os.path.join(self.tmp, "conn")
        os.makedirs(out)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["-o", out, "connect", "example.com:8000", "--local-port", "18000",
                       "--ssh-user", "me", "--ssh-port", "2222"])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertIn("18000:127.0.0.1:8000", payload["tunnel_command"])
        self.assertIn("-p 2222", payload["tunnel_command"])

    def test_unreachable_daemon_error_is_clear(self):
        from opendl.web.remote import RemoteMgr
        r = RemoteMgr("http://127.0.0.1:1", token="t")
        with self.assertRaises(RuntimeError) as cm:
            r.list()
        self.assertIn("cannot reach OpenDL daemon", str(cm.exception))


class TestTuiRegressions(unittest.TestCase):
    def test_format_search_uses_real_newlines(self):
        from opendl.tui import format_search

        class M:
            def list(self):
                return [Job(url="http://x/f", filename="f", status=Status.COMPLETED)]

        out = format_search(M(), "f")
        self.assertNotIn("\\n", out)
        self.assertIn("completed", out)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_rich_80_col_keeps_filename_visible(self):
        from rich.console import Console
        from opendl.tui import build_rich_renderable, handle_key, _TuiState

        class M:
            max_concurrent = 4
            def list(self):
                return [
                    Job(url="http://example.com/archive-v2.tar.gz", filename="archive-v2.tar.gz",
                        status=Status.ACTIVE, total=1000, downloaded=500, speed=100.0),
                    Job(url="http://example.com/broken.zip", filename="broken.zip",
                        status=Status.FAILED, total=500, downloaded=100, error="HTTP 404"),
                ]
            def stats(self):
                return {"total": 2, "active": 1, "queued": 0, "paused": 0,
                        "completed": 0, "failed": 1, "canceled": 0,
                        "downloading_bytes_per_sec": 100.0, "max_concurrent": 4}

        buf = io.StringIO()
        con = Console(file=buf, width=80, force_terminal=False, no_color=True)
        st = _TuiState()
        con.print(build_rich_renderable(M(), st, term_width=80))
        out = buf.getvalue()
        self.assertIn("archive-v2", out)
        self.assertIn("50%", out)
        handle_key(M(), "DOWN", st)
        self.assertEqual(st.selected_idx, 1)
        handle_key(M(), "?", st)
        self.assertIsNotNone(st.modal)
        self.assertEqual(st.modal.kind, "menu_overlay")
        self.assertEqual(st.modal.payload["tab"], "help")
        handle_key(M(), "?", st)
        self.assertIsNone(st.modal)
        handle_key(M(), "\t", st)
        self.assertEqual(st.view, "queues")


class TestAuditFixes(_Temp):
    """Regressions for core networking, daemon, auth, and download integrity fixes."""

    def test_proxy_loopback_bypass_and_socks_filtered(self):
        from unittest import mock
        from opendl.core.net import safe_proxies_for
        fake = {"http": "socks4://127.0.0.1:38691", "https": "socks5://127.0.0.1:38691"}
        with mock.patch("urllib.request.getproxies", return_value=fake):
            self.assertEqual(safe_proxies_for("http://127.0.0.1:1700/api/ls"), {})
            self.assertEqual(safe_proxies_for("http://localhost:8080/x"), {})
            self.assertEqual(safe_proxies_for("https://example.com/file.bin"), {})

    def test_http_single_stream_detects_truncation_when_probe_unknown(self):
        from unittest import mock
        from opendl.core.probe import ProbeInfo
        data = b"Z" * 80_000

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data[:20_000])
                self.wfile.flush()
                self.close_connection = True

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        dest = os.path.join(self.tmp, "trunc.bin")
        unknown = ProbeInfo(url=f"http://127.0.0.1:{port}/trunc.bin",
                            final_url=f"http://127.0.0.1:{port}/trunc.bin",
                            size=-1, supports_ranges=False)
        with mock.patch("opendl.engine.http.probe", return_value=unknown):
            with self.assertRaises(DownloadError):
                HttpEngine().download(unknown.url, dest, connections=1, retries=1)
        self.assertFalse(os.path.exists(dest))

    def test_http_single_stream_respects_domain_limiter(self):
        from opendl.extras import DomainRateLimiter
        data = b"A" * 16_384

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_HEAD(self):
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
            def do_GET(self):
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        dl = DomainRateLimiter()
        dl.set("127.0.0.1", 10_000)
        mock_acq = [0]
        orig = DomainRateLimiter.acquire

        def spy(self_lim, url, n, **kw):
            mock_acq[0] += n
            return orig(self_lim, url, n, **kw)

        dl.acquire = lambda url, n, **kw: spy(dl, url, n, **kw)
        dest = os.path.join(self.tmp, "dom.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/dom.bin", dest, connections=1, domain_limiter=dl)
        self.assertEqual(mock_acq[0], len(data))

    def test_http_redirect_strips_cross_origin_auth_and_blocks_ssrf(self):
        from opendl.extras.integrations import DomainAuth
        auth = DomainAuth()
        auth.add_basic("127.0.0.1", "user", "secret")
        seen_auth = []

        class TargetH(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_HEAD(self):
                seen_auth.append(self.headers.get("Authorization"))
                self.send_response(200); self.send_header("Content-Length", "4"); self.end_headers()
            def do_GET(self):
                seen_auth.append(self.headers.get("Authorization"))
                self.send_response(200); self.send_header("Content-Length", "4"); self.end_headers()
                self.wfile.write(b"okey")

        t_httpd, t_port = _serve(TargetH)
        self.addCleanup(t_httpd.server_close); self.addCleanup(t_httpd.shutdown)

        class RedirH(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_HEAD(self):
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{t_port}/ok.bin")
                self.end_headers()
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{t_port}/ok.bin")
                self.end_headers()

        r_httpd, r_port = _serve(RedirH)
        self.addCleanup(r_httpd.server_close); self.addCleanup(r_httpd.shutdown)

        dest = os.path.join(self.tmp, "redir.bin")
        HttpEngine().download(f"http://127.0.0.1:{r_port}/go", dest, connections=1, auth=auth)
        self.assertTrue(seen_auth)
        self.assertTrue(all(a is None for a in seen_auth), f"auth leaked: {seen_auth}")

        # Blocked redirect fails explicitly
        with self.assertRaises(DownloadError):
            HttpEngine().download(
                f"http://127.0.0.1:{r_port}/go",
                os.path.join(self.tmp, "blocked.bin"),
                redirect_guard=lambda u: "localhost" not in u,
            )

    def test_http_weak_etag_and_changing_connections_resume(self):
        data = os.urandom(200_000)

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", 'W/"weak-1"')
                self.end_headers()
            def do_GET(self):
                if "If-Range" in self.headers and self.headers["If-Range"].startswith("W/"):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                rng = self.headers.get("Range")
                if rng:
                    a, _, b = rng.split("=", 1)[1].partition("-")
                    s = int(a)
                    e = int(b) if b else len(data) - 1
                    body = data[s : e + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {s}-{e}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
                    self.wfile.write(data)

        httpd, port = _serve(H)
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        dest = os.path.join(self.tmp, "weak.bin")
        # Seed stale 4-segment parts dir and resume with connections=2
        parts = dest + ".opendl-parts"
        os.makedirs(parts)
        with open(os.path.join(parts, "seg_000003"), "wb") as f:
            f.write(b"stale")
        with open(dest + ".opendl", "w") as f:
            json.dump({"url": f"http://127.0.0.1:{port}/weak.bin", "total": len(data),
                       "segments": [[0, 49999], [50000, 99999], [100000, 149999], [150000, 199999]],
                       "etag": 'W/"weak-1"'}, f)
        HttpEngine().download(f"http://127.0.0.1:{port}/weak.bin", dest, connections=2)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)
        self.assertFalse(os.path.exists(parts))

    def test_manager_local_checksum_postprocess_failure_and_concurrency_preserve(self):
        src = os.path.join(self.tmp, "src.txt")
        with open(src, "wb") as f:
            f.write(b"hello")
        dl = os.path.join(self.tmp, "dl")
        db = os.path.join(self.tmp, "m.db")
        mgr = DownloadManager(download_dir=dl, db_path=db, max_concurrent=7)
        with self.assertRaises(DownloadError):
            mgr.add(src, checksum="0" * 64)
        mgr.store.close()

        # Re-open with max_concurrent=None: persisted concurrency=7 is preserved
        mgr2 = DownloadManager(download_dir=dl, db_path=db, max_concurrent=None)
        self.addCleanup(mgr2.store.close)
        self.assertEqual(mgr2.max_concurrent, 7)
        self.assertIn("paused", mgr2.stats())

        # Post-process failure marks FAILED and keeps downloaded file on disk
        class OkEngine:
            name = "http"
            def download(self, url, dest, **kw):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(b"not-a-zip")
                return dest

        mgr2._pick_engine = lambda j: OkEngine()
        bad_job = mgr2.add("http://example.invalid/bad.txt", dest_dir=dl, meta={"post_process": {"extract": True}})
        self.assertTrue(mgr2.store.claim_job(bad_job.id, mgr2.worker_id))
        mgr2._run_job(bad_job.id, already_claimed=True)
        got = mgr2.get(bad_job.id)
        self.assertEqual(got.status, Status.FAILED)
        self.assertIn("post-process failed", got.error)
        self.assertTrue(os.path.exists(got.dest))

    def test_daemon_and_webui_security_and_endpoints(self):
        from opendl.web.daemon import _make_handler
        from opendl.core.net import urlopen_safe
        from opendl.web.dashboard import DASHBOARD_HTML
        self.assertIn("esc(", DASHBOARD_HTML)
        self.assertNotIn("localStorage.getItem('opendl_token')", DASHBOARD_HTML)
        self.assertIn("/api/auth/login", DASHBOARD_HTML)
        self.assertIn("concVal", DASHBOARD_HTML)
        self.assertNotIn("onclick=\"op(", DASHBOARD_HTML)

        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "d.db"))
        self.addCleanup(mgr.store.close)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "t0k"))
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)

        def call(path, raw_body=None, method=None):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=raw_body,
                headers={"Authorization": "Bearer t0k", "Content-Type": "application/json"},
                method=method or ("POST" if raw_body is not None else "GET"),
            )
            try:
                with urlopen_safe(req, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        st, _ = call("/api/pause", b"{bad-json")
        self.assertEqual(st, 400)
        st, _ = call("/api/pause", b"{}")
        self.assertEqual(st, 400)
        st, res = call("/api/add", json.dumps({"urls": "http://127.0.0.1:1/one.bin"}).encode())
        self.assertEqual(st, 200)
        self.assertEqual(len(res["data"]), 1)
        st, _ = call("/api/pause_all", b"{}")
        self.assertEqual(st, 200)
        st, sc = call("/api/schedule", json.dumps({"kind": "daily", "at": "03:00"}).encode())
        self.assertEqual(st, 200)
        st, _ = call("/api/schedule_rm", json.dumps({"id": sc["data"]["id"]}).encode())
        self.assertEqual(st, 200)

    def test_cli_utility_no_db_token_and_log_format(self):
        from unittest import mock
        from opendl.cli import main
        state_dir = os.path.join(self.tmp, "state")
        os.makedirs(state_dir)
        with open(os.path.join(state_dir, "opendl.token"), "w", encoding="utf-8") as f:
            f.write("state-tok")
        util_dir = os.path.join(self.tmp, "util")
        os.makedirs(util_dir)
        # A stray token inside the download folder must never be read as state.
        with open(os.path.join(util_dir, "opendl.token"), "w", encoding="utf-8") as f:
            f.write("download-dir-token-must-be-ignored")
        with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": state_dir}, clear=False):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main(["-o", util_dir, "token"])
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "state-tok")

            # -o selects the download folder only; state stays in OPENDL_STATE_DIR.
            buf_ls = io.StringIO()
            with contextlib.redirect_stdout(buf_ls):
                rc_ls = main(["-o", util_dir, "ls"])
            self.assertEqual(rc_ls, 0)
        self.assertFalse(os.path.exists(os.path.join(util_dir, "opendl.db")))
        self.assertTrue(os.path.exists(os.path.join(state_dir, "opendl.db")))

        db_tok_dir = os.path.join(self.tmp, "db_tok")
        os.makedirs(db_tok_dir)
        with open(os.path.join(db_tok_dir, "opendl.token"), "w", encoding="utf-8") as f:
            f.write("db-dir-tok")
        buf_db = io.StringIO()
        with contextlib.redirect_stdout(buf_db):
            rc_db = main(["--db", os.path.join(db_tok_dir, "custom.db"), "token"])
        self.assertEqual(rc_db, 0)
        self.assertEqual(buf_db.getvalue().strip(), "db-dir-tok")
        self.assertFalse(os.path.exists(os.path.join(db_tok_dir, "custom.db")))

        db = os.path.join(self.tmp, "log.db")
        st = Store(db)
        from opendl.core.model import Event
        st.record_event(Event(type="job.failed", job_id="j1", queue="default", data={"error": "boom"}))
        st.close()
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc = main(["--db", db, "log", "-n", "5"])
        self.assertEqual(rc, 0)
        self.assertRegex(buf2.getvalue(), r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        self.assertIn("err=boom", buf2.getvalue())

    def test_all_python_sources_have_no_utf8_bom(self):
        import ast
        import glob
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for pattern in ("opendl/**/*.py", "tests/**/*.py", "scripts/*.py"):
            for p in glob.glob(os.path.join(root, pattern), recursive=True):
                with open(p, "rb") as _f:
                    raw = _f.read()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"BOM found in {p}")
                ast.parse(raw.decode("utf-8"), filename=p)


    def test_single_manager_dispatch_lock_per_db(self):
        dl = tempfile.mkdtemp(prefix="opendl-lock-")
        db = os.path.join(dl, "t.db")
        m1 = DownloadManager(download_dir=dl, db_path=db)
        m2 = DownloadManager(download_dir=dl, db_path=db)
        try:
            m1.start()
            self.assertTrue(os.path.exists(db + ".worker.lock"))
            with self.assertRaises(RuntimeError):
                m2.start()
            m1.stop()
            # The lock file must outlive release: unlinking it races two dispatchers.
            self.assertTrue(os.path.exists(db + ".worker.lock"))
            m2.start()
            m2.stop()
        finally:
            try:
                m1.stop()
            except Exception:
                pass
            try:
                m2.stop()
            except Exception:
                pass
            m1.store.close()
            m2.store.close()
            shutil.rmtree(dl, ignore_errors=True)

    def test_retry_delay_is_longer_for_transient_tls_errors(self):
        class SSLEOFError(Exception):
            pass

        self.assertGreaterEqual(_retry_delay(0, SSLEOFError()), 2.0)
        self.assertLessEqual(_retry_delay(2, ValueError("bad value")), 3.0)


class TestEngineOverhaulAndNetworkRegressions(_Temp):
    """Regressions for v2 spans, redirect header stripping, pause/concurrency, proxy tunneling, duplicates, and CLI/daemon."""

    def test_http_module_imports_cleanly_in_fresh_process(self):
        import subprocess
        import sys
        p = subprocess.run(
            [sys.executable, "-c", "import opendl.engine.http; print('ok')"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ok", p.stdout)

    def test_cross_origin_redirect_strips_sensitive_headers_across_probe_and_engines(self):
        from unittest import mock
        from opendl.extras.integrations import DomainAuth
        from opendl.engine.aria2 import Aria2Engine
        from opendl.engine.ytdlp import YtDlpEngine

        target_seen = []
        src_seen = []

        class TargetH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                target_seen.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(200)
                self.send_header("Content-Length", "11")
                self.end_headers()

            def do_GET(self):
                target_seen.append({k.lower(): v for k, v in self.headers.items()})
                body = b"hello world"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        t_srv, t_port = _serve(TargetH)
        self.addCleanup(t_srv.server_close)
        self.addCleanup(t_srv.shutdown)

        class SrcH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _redir(self):
                src_seen.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{t_port}/final.bin")
                self.end_headers()

            do_HEAD = _redir
            do_GET = _redir

        s_srv, s_port = _serve(SrcH)
        self.addCleanup(s_srv.server_close)
        self.addCleanup(s_srv.shutdown)

        auth = DomainAuth()
        auth.add_basic("localhost", "u", "p")
        auth.add_cookie("localhost", "sid=secret")

        info = probe(f"http://localhost:{s_port}/file.bin", auth=auth)
        self.assertEqual(info.size, 11)
        self.assertTrue(src_seen[0].get("authorization"))
        self.assertEqual(src_seen[0].get("cookie"), "sid=secret")
        # Cross-origin (localhost -> 127.0.0.1) MUST strip both Authorization and Cookie
        self.assertNotIn("authorization", target_seen[0])
        self.assertNotIn("cookie", target_seen[0])

        target_seen.clear()
        dest = os.path.join(self.tmp, "out.bin")
        HttpEngine().download(
            f"http://localhost:{s_port}/file.bin",
            dest, connections=1, auth=auth,
        )
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"hello world")
        self.assertFalse(any("authorization" in h or "cookie" in h for h in target_seen))

        # Aria2Engine and YtDlpEngine must strip origin Authorization/Cookie when redirect crosses origins
        from opendl.core.probe import ProbeInfo
        fake_dest = os.path.join(self.tmp, "a2.bin")
        with open(fake_dest, "wb") as f:
            f.write(b"123")
        rpc_calls = []

        class FakeProc:
            returncode = 0
            stdout = io.BytesIO(b"")

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        def fake_rpc(_self, _p, _s, method, params):
            rpc_calls.append((method, params))
            if method == "aria2.getVersion":
                return {"version": "1"}
            if method == "aria2.addUri":
                return "gid1"
            if method == "aria2.tellStatus":
                return {"status": "complete", "completedLength": "3", "totalLength": "3", "downloadSpeed": "0"}
            return "OK"

        with mock.patch("shutil.which", return_value="mock-bin"), \
             mock.patch("opendl.engine.aria2.probe", return_value=ProbeInfo(url=f"http://localhost:{s_port}/file.bin", final_url=f"http://other.example:{t_port}/x", size=11)), \
             mock.patch("opendl.engine.aria2.subprocess.Popen", return_value=FakeProc()), \
             mock.patch.object(Aria2Engine, "_rpc", fake_rpc):
            Aria2Engine().download(
                f"http://localhost:{s_port}/file.bin",
                fake_dest, auth=auth,
                headers={"Authorization": "Bearer secret", "Cookie": "sid=secret"},
                redirect_guard=lambda u: True,
            )
            add_opts = [p[1] for m, p in rpc_calls if m == "aria2.addUri"][0]
            flat_args = json.dumps(add_opts)
            self.assertNotIn("sid=secret", flat_args)
            self.assertNotIn("Basic ", flat_args)
            self.assertNotIn("Bearer secret", flat_args)

        seen_yt_cmds = []

        def fake_yt_popen(cmd, **kw):
            seen_yt_cmds.append(list(cmd))
            class _Stop(RuntimeError):
                pass
            raise _Stop("inspected")

        with mock.patch("shutil.which", return_value="mock-bin"), \
             mock.patch("opendl.engine.ytdlp.probe", return_value=ProbeInfo(url=f"http://localhost:{s_port}/file.bin", final_url=f"http://other.example:{t_port}/x", size=11)), \
             mock.patch("opendl.engine.ytdlp.subprocess.Popen", fake_yt_popen):
            with self.assertRaises(RuntimeError):
                YtDlpEngine().download(
                    f"http://localhost:{s_port}/file.bin",
                    os.path.join(self.tmp, "yt.bin"),
                    auth=auth,
                    headers={"Authorization": "Bearer secret", "Cookie": "sid=secret"},
                    redirect_guard=lambda u: True,
                )
            flat_yt = " ".join(seen_yt_cmds[0])
            self.assertNotIn("sid=secret", flat_yt)
            self.assertNotIn("Basic ", flat_yt)
            self.assertNotIn("Bearer secret", flat_yt)

    def test_redirect_preserves_v2_partial_resume_and_416_finalizes_complete_single_stream(self):
        payload = os.urandom(65536)

        class RedirRangeH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                if self.path == "/alias":
                    self.send_response(302)
                    self.send_header("Location", "/real.bin")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"r1"')
                self.end_headers()

            def do_GET(self):
                if self.path == "/alias":
                    self.send_response(302)
                    self.send_header("Location", "/real.bin")
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if rng:
                    s_str, e_str = rng.replace("bytes=", "").split("-")
                    s = int(s_str)
                    e = int(e_str) if e_str else len(payload) - 1
                    chunk = payload[s:e + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.send_header("ETag", '"r1"')
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        srv, port = _serve(RedirRangeH)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        dest = os.path.join(self.tmp, "redir.bin")
        # Seed partial pre-allocated v1 .part with total=0 (like legacy paused redirects)
        with open(dest + ".part", "wb") as f:
            f.write(payload[:16384])
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({"url": f"http://127.0.0.1:{port}/alias", "total": 0, "etag": None}, f)

        HttpEngine().download(
            f"http://127.0.0.1:{port}/alias",
            dest, connections=4,
        )
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), payload)

        # Single-stream HTTP 416 when .part is already complete (no Content-Length) must finalize cleanly!
        body2 = b"complete-unknown-length-payload" * 20

        class Only416H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                if self.headers.get("Range") == f"bytes={len(body2)}-":
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body2)}")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body2)

        srv2, port2 = _serve(Only416H)
        self.addCleanup(srv2.server_close)
        self.addCleanup(srv2.shutdown)

        dest2 = os.path.join(self.tmp, "single416.bin")
        with open(dest2 + ".part", "wb") as f:
            f.write(body2)
        with open(dest2 + ".opendl", "w", encoding="utf-8") as f:
            json.dump({"url": f"http://127.0.0.1:{port2}/s.bin", "total": 0, "etag": None}, f)
        HttpEngine().download(f"http://127.0.0.1:{port2}/s.bin", dest2, connections=1)
        with open(dest2, "rb") as f:
            self.assertEqual(f.read(), body2)
        self.assertFalse(os.path.exists(dest2 + ".part"))

    def test_v2_spans_rebalance_when_connections_change_on_resume(self):
        from tests.rangeserver import start_server
        src_dir = os.path.join(self.tmp, "www")
        dl_dir = os.path.join(self.tmp, "dl")
        os.makedirs(src_dir)
        os.makedirs(dl_dir)
        data = os.urandom(256 * 1024)
        with open(os.path.join(src_dir, "rebal.bin"), "wb") as f:
            f.write(data)
        httpd, port = start_server(src_dir)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        dest = os.path.join(dl_dir, "rebal.bin")
        # Seed preallocated .part with 2 partial spans written out of 256 KiB
        with open(dest + ".part", "wb") as f:
            f.truncate(len(data))
            f.seek(0)
            f.write(data[:40000])
            f.seek(131072)
            f.write(data[131072:170000])
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({
                "version": 2,
                "url": f"http://127.0.0.1:{port}/rebal.bin",
                "total": len(data),
                "etag": None,
                "spans": [[0, 40000, 131071], [131072, 170000 - 131072, len(data) - 1]],
            }, f)

        # Resume with 8 connections -> should split the remaining gaps into 8 spans and finish byte-identical
        HttpEngine().download(
            f"http://127.0.0.1:{port}/rebal.bin",
            dest, connections=8,
        )
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), data)

    def test_pause_closes_slow_stream_frees_slot_and_resume_respects_max_concurrent(self):
        stop_srv = threading.Event()
        self.addCleanup(stop_srv.set)

        class TrickleH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "1048576")
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "1048576")
                self.end_headers()
                try:
                    if "/fast.bin" in self.path:
                        self.wfile.write(b"x" * 1024)
                        return
                    for _ in range(200):
                        if stop_srv.is_set():
                            break
                        self.wfile.write(b"a" * 4096)
                        self.wfile.flush()
                        time.sleep(0.05)
                except OSError:
                    pass

        class FastOrTrickleH(TrickleH):
            def do_HEAD(self):
                self.send_response(200)
                sz = "1024" if "/fast.bin" in self.path else "1048576"
                self.send_header("Content-Length", sz)
                self.end_headers()

        srv, port = _serve(FastOrTrickleH)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "conc.db"),
                              max_concurrent=1, default_connections=1, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        mgr.start()

        j1 = mgr.add(f"http://127.0.0.1:{port}/slow1.bin")
        j2 = mgr.add(f"http://127.0.0.1:{port}/slow2.bin")
        # Wait until j1 is active
        t0 = time.time()
        while (mgr.get(j1.id).status != Status.ACTIVE) and time.time() - t0 < 5:
            time.sleep(0.02)
        self.assertEqual(mgr.get(j1.id).status, Status.ACTIVE)

        # Pause j1 -> socket must close rapidly, slot freed, j2 becomes ACTIVE
        t_pause = time.time()
        self.assertTrue(mgr.pause(j1.id))
        while (mgr.get(j1.id).status != Status.PAUSED or mgr.get(j2.id).status != Status.ACTIVE) and time.time() - t_pause < 5:
            time.sleep(0.03)
        self.assertLess(time.time() - t_pause, 3.0)
        self.assertEqual(mgr.get(j1.id).status, Status.PAUSED)
        self.assertEqual(mgr.get(j2.id).status, Status.ACTIVE)

        # Resume j1 while j2 holds the single slot (max_concurrent=1) -> j1 MUST wait in QUEUED
        self.assertTrue(mgr.resume(j1.id))
        time.sleep(0.25)
        self.assertEqual(mgr.get(j1.id).status, Status.QUEUED)
        self.assertEqual(mgr.stats()["active"], 1)
        mgr.pause(j1.id)
        mgr.pause(j2.id)

    def test_socks5_and_http_proxy_tunneling_plus_loopback_bypass(self):
        from unittest import mock
        from opendl.core.net import resolve_proxy_for

        # 1) Windows socks4/socks system proxy resolution + loopback bypass
        with mock.patch("urllib.request.getproxies", return_value={
            "socks": "socks://127.0.0.1:20315",
            "http": "socks4://127.0.0.1:20315",
            "https": "socks4://127.0.0.1:20315",
        }):
            self.assertEqual(resolve_proxy_for("https://example.com/a.bin", proxy_mode="system"), "socks5://127.0.0.1:20315")
            self.assertIsNone(resolve_proxy_for("http://127.0.0.1:8080/a.bin", proxy_mode="system"))
            self.assertIsNone(resolve_proxy_for("https://example.com/a.bin", proxy_mode="direct"))

        # 2) Real local origin HTTP server + local SOCKS5 (ATYP=0x03) + local HTTP CONNECT proxy
        from tests.rangeserver import start_server
        www = os.path.join(self.tmp, "www")
        os.makedirs(www)
        payload = b"proxy-payload-" * 2048
        with open(os.path.join(www, "proxied.bin"), "wb") as f:
            f.write(payload)
        origin_httpd, origin_port = start_server(www)
        self.addCleanup(origin_httpd.server_close)
        self.addCleanup(origin_httpd.shutdown)

        socks5_hits = []
        stop_proxies = threading.Event()
        self.addCleanup(stop_proxies.set)

        def _relay(a: socket.socket, b: socket.socket):
            import select
            try:
                while not stop_proxies.is_set():
                    r, _, _ = select.select([a, b], [], [], 0.1)
                    if not r:
                        continue
                    for s in r:
                        data = s.recv(16384)
                        if not data:
                            return
                        (b if s is a else a).sendall(data)
            except OSError:
                pass
            finally:
                for s in (a, b):
                    try:
                        s.close()
                    except OSError:
                        pass

        # Mock SOCKS5 server (supports ATYP=0x03 domain name mapping remote.test -> 127.0.0.1)
        s5_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s5_sock.bind(("127.0.0.1", 0))
        s5_sock.listen(16)
        s5_port = s5_sock.getsockname()[1]
        self.addCleanup(s5_sock.close)

        def _s5_accept():
            s5_sock.settimeout(0.2)
            while not stop_proxies.is_set():
                try:
                    cli, _ = s5_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break

                def _handle_s5(c=cli):
                    try:
                        ver, nmethods = c.recv(2)
                        c.recv(nmethods)
                        c.sendall(b"\x05\x00")
                        hdr = c.recv(4)
                        if len(hdr) < 4 or hdr[3] != 3:
                            c.close()
                            return
                        dlen = c.recv(1)[0]
                        dhost = c.recv(dlen).decode("ascii")
                        dport = int.from_bytes(c.recv(2), "big")
                        socks5_hits.append((dhost, dport))
                        target_host = "127.0.0.1" if dhost == "remote.test" else dhost
                        up = socket.create_connection((target_host, dport), timeout=3)
                        c.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
                        _relay(c, up)
                    except OSError:
                        c.close()

                threading.Thread(target=_handle_s5, daemon=True).start()

        threading.Thread(target=_s5_accept, daemon=True).start()

        # Download via HttpEngine with custom SOCKS5 proxy and multi-segment connections=3
        dest_s5 = os.path.join(self.tmp, "via_s5.bin")
        HttpEngine().download(
            f"http://remote.test:{origin_port}/proxied.bin",
            dest_s5,
            connections=3,
            proxy_mode="custom",
            proxy_url=f"socks5://127.0.0.1:{s5_port}",
        )
        with open(dest_s5, "rb") as f:
            self.assertEqual(f.read(), payload)
        self.assertGreaterEqual(len(socks5_hits), 1)
        self.assertEqual(socks5_hits[0], ("remote.test", origin_port))

        # Mock HTTP forwarding proxy server
        http_proxy_hits = []
        hp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        hp_sock.bind(("127.0.0.1", 0))
        hp_sock.listen(16)
        hp_port = hp_sock.getsockname()[1]
        self.addCleanup(hp_sock.close)

        def _hp_accept():
            hp_sock.settimeout(0.2)
            while not stop_proxies.is_set():
                try:
                    cli, _ = hp_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break

                def _handle_hp(c=cli):
                    try:
                        req_line = b""
                        while b"\r\n\r\n" not in req_line:
                            chunk = c.recv(4096)
                            if not chunk:
                                c.close()
                                return
                            req_line += chunk
                        first = req_line.split(b"\r\n", 1)[0].decode("latin1")
                        method, target, _ = first.split(" ", 2)
                        http_proxy_hits.append((method, target))
                        # Handle absolute-form HTTP proxy request OR CONNECT tunnel
                        if method.upper() == "CONNECT":
                            h, p_s = target.rsplit(":", 1)
                            up = socket.create_connection(("127.0.0.1" if h == "remote.test" else h, int(p_s)), timeout=3)
                            c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                            _relay(c, up)
                        else:
                            from urllib.parse import urlparse as _up
                            u = _up(target)
                            up = socket.create_connection(("127.0.0.1" if u.hostname == "remote.test" else u.hostname, u.port or 80), timeout=3)
                            rel_path = (u.path or "/") + (("?" + u.query) if u.query else "")
                            rest = req_line.split(b"\r\n", 1)[1]
                            up.sendall(f"{method} {rel_path} HTTP/1.1\r\n".encode("latin1") + rest)
                            _relay(c, up)
                    except OSError:
                        c.close()

                threading.Thread(target=_handle_hp, daemon=True).start()

        threading.Thread(target=_hp_accept, daemon=True).start()
        dest_hp = os.path.join(self.tmp, "via_http_proxy.bin")
        HttpEngine().download(
            f"http://remote.test:{origin_port}/proxied.bin",
            dest_hp,
            connections=2,
            proxy_mode="custom",
            proxy_url=f"http://127.0.0.1:{hp_port}",
        )
        with open(dest_hp, "rb") as f:
            self.assertEqual(f.read(), payload)
        self.assertGreaterEqual(len(http_proxy_hits), 1)

    def test_duplicate_url_policies_smart_resume_skip_rename_overwrite_error(self):
        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "dup.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        url = "https://cdn.example.com/archive.zip#frag"
        url_same = "HTTPS://CDN.EXAMPLE.COM:443/archive.zip"

        # 1) Queued job + smart -> returns existing queued job
        j1 = mgr.add(url, on_duplicate="policy")
        j2 = mgr.add(url_same, on_duplicate="policy")
        self.assertEqual(j1.id, j2.id)
        self.assertTrue(getattr(j2, "_duplicate", False))

        # 2) Paused job + smart -> resumes existing
        mgr.pause(j1.id)
        self.assertEqual(mgr.get(j1.id).status, Status.PAUSED)
        j3 = mgr.add(url_same, on_duplicate="smart")
        self.assertEqual(j3.id, j1.id)
        self.assertEqual(j3.status, Status.QUEUED)
        self.assertEqual(getattr(j3, "_duplicate_action", ""), "resumed")

        # 3) Completed job WITH file on disk -> smart skips, error raises, rename adds new job, overwrite replaces
        j3.status = Status.COMPLETED
        with open(j3.dest, "wb") as f:
            f.write(b"done")
        mgr.store.upsert_job(j3)

        j_skip = mgr.add(url_same, on_duplicate="smart")
        self.assertEqual(j_skip.id, j3.id)
        self.assertEqual(getattr(j_skip, "_duplicate_action", ""), "already_completed")

        with self.assertRaises(DownloadError):
            mgr.add(url_same, on_duplicate="error")

        j_ren = mgr.add(url_same, on_duplicate="rename")
        self.assertNotEqual(j_ren.id, j3.id)

        # Delete j3 file from disk -> smart removes stale completed entry and re-queues fresh job
        os.remove(j3.dest)
        mgr.remove(j_ren.id, purge=False)
        j_readd = mgr.add(url_same, on_duplicate="smart")
        self.assertEqual(j_readd.status, Status.QUEUED)

    def test_cli_mcp_arg_forwarding_and_daemon_discovery_and_stop(self):
        from opendl.cli import main
        from opendl.web.daemon import _ReuseThreadingHTTPServer, _make_handler, write_daemon_info, remove_daemon_info, discover_running_daemon
        from unittest import mock

        # Verify `opendl mcp --root ...` forwards cleanly without argparse choking on MCP flags
        with mock.patch("opendl.mcp.server.main", return_value=0) as mocked_mcp:
            rc = main(["mcp", "--root", self.tmp, "--protocol", "legacy"])
            self.assertEqual(rc, 0)
            mocked_mcp.assert_called_once_with(["--root", self.tmp, "--protocol", "legacy"])

        # Real daemon lifecycle via discover_running_daemon + `opendl server status` + `opendl server stop`
        db = os.path.join(self.tmp, "cli-daemon.db")
        mgr = DownloadManager(download_dir=self.tmp, db_path=db, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        mgr.start()
        httpd = _ReuseThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "cli-tok-123"))
        port = httpd.server_address[1]
        from opendl.web.daemon import ensure_token
        ensure_token(mgr, "cli-tok-123")
        write_daemon_info(mgr, "127.0.0.1", port, "http")
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        self.addCleanup(remove_daemon_info, db)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        info = discover_running_daemon(db)
        self.assertIsNotNone(info)
        self.assertEqual(info["port"], port)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_st = main(["--db", db, "server", "status", "--json"])
        self.assertEqual(rc_st, 0)
        self.assertEqual(json.loads(buf.getvalue())["port"], port)

        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            rc_stop = main(["--db", db, "server", "stop"])
        self.assertEqual(rc_stop, 0)
        self.assertIn("stopped", buf2.getvalue().lower())

    def test_pause_during_slow_probe_does_not_clobber_status_and_settings_rev_syncs(self):
        class SlowProbeH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                time.sleep(0.25)
                self.send_response(200)
                self.send_header("Content-Length", "65536")
                self.send_header("Content-Disposition", 'attachment; filename="resolved_name.bin"')
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "65536")
                self.end_headers()
                self.wfile.write(b"z" * 65536)

        srv, port = _serve(SlowProbeH)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        db = os.path.join(self.tmp, "probe_race.db")
        mgr = DownloadManager(download_dir=self.tmp, db_path=db, max_concurrent=1,
                              default_connections=1, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        mgr.start()

        j1 = mgr.add(f"http://127.0.0.1:{port}/initial.bin")
        t0 = time.time()
        while mgr.get(j1.id).status != Status.ACTIVE and time.time() - t0 < 5:
            time.sleep(0.01)
        self.assertEqual(mgr.get(j1.id).status, Status.ACTIVE)

        # Pause while HEAD probe is in-flight, then immediately resume before probe returns
        self.assertTrue(mgr.pause(j1.id))
        self.assertEqual(mgr.get(j1.id).status, Status.PAUSED)
        # Keep slot occupied with a second job? No: test that pause alone isn't overwritten back to ACTIVE!
        time.sleep(0.45)
        self.assertEqual(mgr.get(j1.id).status, Status.PAUSED)

        # Cross-process settings revision sync check
        mgr2 = DownloadManager(download_dir=self.tmp, db_path=db, auto_categorize=False)
        self.addCleanup(mgr2.store.close)
        mgr2.update_config(proxy_mode="direct", duplicate_policy="skip", speed_limit=123456, max_concurrent=3)
        mgr._sync_config_from_store()
        self.assertEqual(mgr.proxy_mode, "direct")
        self.assertEqual(mgr.duplicate_policy, "skip")
        self.assertEqual(mgr.speed_limit, 123456)
        self.assertEqual(mgr.max_concurrent, 3)

    def test_blocking_kw_engine_pause_resume_does_not_deadlock(self):
        class BlockingKwEngine:
            name = "blocking_kw"

            def download(self, url, dest, **kw):
                pe = kw["pause_event"]
                se = kw["stop_event"]
                for _ in range(15):
                    if se.is_set():
                        raise DownloadError("canceled")
                    while pe.is_set():
                        time.sleep(0.02)
                        if se.is_set():
                            raise DownloadError("canceled")
                    time.sleep(0.01)
                with open(dest, "wb") as f:
                    f.write(b"ok")
                return dest

        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "kw.db"),
                              max_concurrent=1, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        mgr._pick_engine = lambda j: BlockingKwEngine()
        mgr.start()

        j = mgr.add("http://example.invalid/kw.bin")
        t0 = time.time()
        while mgr.get(j.id).status != Status.ACTIVE and time.time() - t0 < 3:
            time.sleep(0.01)
        self.assertEqual(mgr.get(j.id).status, Status.ACTIVE)
        self.assertTrue(mgr.pause(j.id))
        time.sleep(0.08)
        self.assertTrue(mgr.resume(j.id))
        self.assertTrue(mgr.wait([j.id], timeout=5))
        self.assertEqual(mgr.get(j.id).status, Status.COMPLETED)

    def test_capped_206_and_fast_sibling_abort_and_probe_retry(self):
        payload = os.urandom(300_000)

        class Capped206H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                rng = self.headers.get("Range")
                if rng:
                    s_s, e_s = rng.replace("bytes=", "").split("-")
                    s = int(s_s)
                    req_e = int(e_s) if e_s else len(payload) - 1
                    e = min(req_e, s + 65535, len(payload) - 1)
                    chunk = payload[s : e + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

        srv, port = _serve(Capped206H)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        dest = os.path.join(self.tmp, "capped.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/c.bin", dest, connections=2, retries=1)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), payload)

        # Sibling fast abort when one span permanently 404s while another streams slowly
        class OneBadSpanH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "524288")
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                rng = self.headers.get("Range") or ""
                if "bytes=0-" in rng:
                    self.send_response(206)
                    self.send_header("Content-Range", "bytes 0-262143/524288")
                    self.send_header("Content-Length", "262144")
                    self.end_headers()
                    for _ in range(30):
                        try:
                            self.wfile.write(b"a" * 8192)
                            self.wfile.flush()
                            time.sleep(0.15)
                        except OSError:
                            break
                else:
                    self.send_response(404)
                    self.end_headers()

        srv2, port2 = _serve(OneBadSpanH)
        self.addCleanup(srv2.server_close)
        self.addCleanup(srv2.shutdown)
        t_s = time.monotonic()
        with self.assertRaises(DownloadError):
            HttpEngine().download(f"http://127.0.0.1:{port2}/bad.bin", os.path.join(self.tmp, "bad.bin"),
                                  connections=2, retries=0)
        # Slow sibling would take ~4.5s (30 * 0.15s) if not aborted early; allow headroom for busy CI runners.
        self.assertLess(time.monotonic() - t_s, 2.5)

        # Transient probe error retries once and succeeds
        calls = [0]

        class FlakyProbeH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                calls[0] += 1
                if calls[0] == 1:
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Length", "12345")
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                calls[0] += 1
                if calls[0] <= 2:
                    self.close_connection = True
                    return
                self.send_response(206)
                self.send_header("Content-Range", "bytes 0-0/12345")
                self.send_header("Content-Length", "1")
                self.end_headers()
                self.wfile.write(b"x")

        srv3, port3 = _serve(FlakyProbeH)
        self.addCleanup(srv3.server_close)
        self.addCleanup(srv3.shutdown)
        pinfo = probe(f"http://127.0.0.1:{port3}/flaky.bin", retries=1)
        self.assertEqual(pinfo.size, 12345)
        self.assertTrue(pinfo.supports_ranges)

    def test_mirror_failover_drops_stale_probe_info(self):
        class PrimaryH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "12")
                self.end_headers()

            def do_GET(self):
                self.send_response(500)
                self.end_headers()

        class MirrorH(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", "12")
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "12")
                self.end_headers()
                self.wfile.write(b"mirror-works")

        s1, p1 = _serve(PrimaryH)
        s2, p2 = _serve(MirrorH)
        self.addCleanup(s1.server_close); self.addCleanup(s1.shutdown)
        self.addCleanup(s2.server_close); self.addCleanup(s2.shutdown)

        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "mir.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        mgr.start()
        j = mgr.add(f"http://127.0.0.1:{p1}/f.bin", mirrors=[f"http://127.0.0.1:{p2}/f.bin"], retries=0)
        self.assertTrue(mgr.wait([j.id], timeout=10))
        got = mgr.get(j.id)
        self.assertEqual(got.status, Status.COMPLETED)
        with open(got.dest, "rb") as f:
            self.assertEqual(f.read(), b"mirror-works")

    def test_remote_add_dest_dir_and_duplicate_attrs_plus_passive_web(self):
        from opendl.web.daemon import _ReuseThreadingHTTPServer, _make_handler
        from opendl.web.remote import RemoteMgr

        dl1 = os.path.join(self.tmp, "dl1")
        dl2 = os.path.join(self.tmp, "dl2")
        os.makedirs(dl1)
        os.makedirs(dl2)
        m = DownloadManager(download_dir=dl1, db_path=os.path.join(self.tmp, "rem.db"), auto_categorize=False)
        self.addCleanup(m.store.close)
        srv = _ReuseThreadingHTTPServer(("127.0.0.1", 0), _make_handler(m, "tok"))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)

        rm = RemoteMgr(f"http://127.0.0.1:{srv.server_address[1]}", token="tok")
        j1 = rm.add("http://example.invalid/item.bin", dest_dir=dl2, on_duplicate="policy")
        self.assertEqual(os.path.dirname(j1.dest), os.path.abspath(dl2))
        self.assertFalse(j1._duplicate)
        j2 = rm.add("http://example.invalid/item.bin", dest_dir=dl2, on_duplicate="policy")
        self.assertEqual(j2.id, j1.id)
        self.assertTrue(j2._duplicate)

        # `opendl web` / `opendl server start` must attach passively without crashing if MCP holds lock
        from opendl.cli import main as cli_main
        db_shared = os.path.join(self.tmp, "shared_cli.db")
        m_mcp = DownloadManager(download_dir=dl1, db_path=db_shared)
        m_mcp.start()
        self.addCleanup(m_mcp.store.close)
        self.addCleanup(m_mcp.stop)

        from unittest import mock
        called = []
        with mock.patch("opendl.web.daemon.serve", side_effect=lambda mgr, **kw: called.append(mgr._passive)):
            rc = cli_main(["--db", db_shared, "-o", dl1, "web", "--port", "0"])
        self.assertEqual(rc, 0)
        self.assertEqual(called, [True])


class TestFsUtil(unittest.TestCase):
    def test_secure_file_permissions(self):
        from opendl.core.fsutil import secure_file_permissions
        fd, path = tempfile.mkstemp(prefix="opendl-sec-")
        os.close(fd)
        try:
            secure_file_permissions(path)
            self.assertTrue(os.path.isfile(path))
            if os.name != "nt":
                import stat
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


class TestMetricsText(unittest.TestCase):
    def test_render_job_metrics(self):
        from opendl.core.metrics import render_job_metrics
        text = render_job_metrics({
            "total": 2, "active": 1, "queued": 1, "paused": 0, "completed": 0,
            "failed": 0, "canceled": 0, "downloading_bytes_per_sec": 10.5,
        })
        self.assertIn("opendl_total 2", text)
        self.assertIn("opendl_paused 0", text)
        self.assertIn("opendl_downloading_bytes_per_second 10.5", text)


if __name__ == "__main__":
    unittest.main()
