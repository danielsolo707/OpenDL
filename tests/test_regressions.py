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
from opendl.engine.http import DownloadError, HttpEngine, file_checksum, validate_checksum_type
from opendl.core.model import Job, Schedule, Status
from opendl.core.probe import probe
from opendl.core.scheduler import should_fire
from opendl.core.store import Store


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
        self.assertEqual(code("/api/status?token=tok"), 200)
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
            rc = main(["-o", out, "fetch", f"http://127.0.0.1:{port}/f.bin", "-o", out])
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
        self.assertIn("50.0%", out)
        handle_key(M(), "DOWN", st)
        self.assertEqual(st.selected_idx, 1)
        handle_key(M(), "?", st)
        self.assertTrue(st.show_help)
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
        self.assertIn("qsTok || localStorage.getItem('opendl_token')", DASHBOARD_HTML)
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
        from opendl.cli import main
        util_dir = os.path.join(self.tmp, "util")
        os.makedirs(util_dir)
        with open(os.path.join(util_dir, "opendl.token"), "w", encoding="utf-8") as f:
            f.write("my-daemon-tok")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["-o", util_dir, "token"])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "my-daemon-tok")
        self.assertFalse(os.path.exists(os.path.join(util_dir, "opendl.db")))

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


if __name__ == "__main__":
    unittest.main()
