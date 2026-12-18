"""Regression tests for Item 6 (checksum mismatch quarantine) and core/engine bug fixes."""
from __future__ import annotations

import datetime
import hashlib
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendl.core import DownloadManager
from opendl.core.errors import DownloadError
from opendl.core.model import Job, Queue, Status
from opendl.core.net import is_loopback_host, open_socks4a_socket, parse_bytes
from opendl.core.probe import _SafeRedirectHandler, sanitize_filename
from opendl.core.ratelimit import RateLimiter
from opendl.core.scheduler import next_fire
from opendl.core.model import Schedule
from opendl.engine.http import HttpEngine
from tests.rangeserver import start_server


class TestChecksumQuarantineAndCoreFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-item6-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.www = os.path.join(self.tmp, "www")
        os.makedirs(self.www, exist_ok=True)
        self.httpd, self.port = start_server(self.www)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def _url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.port}/{name}"

    def test_checksum_mismatch_quarantines_instead_of_deleting_multi_and_single(self):
        # Multi-segment payload (> 128 KiB)
        payload = b"QUARANTINE-DATA-" * 12000  # 192,000 bytes
        with open(os.path.join(self.www, "corrupt_multi.bin"), "wb") as f:
            f.write(payload)
        actual_sha = hashlib.sha256(payload).hexdigest()
        bad_sha = "0" * 64

        out_dir = os.path.join(self.tmp, "out")
        os.makedirs(out_dir, exist_ok=True)
        dest_multi = os.path.join(out_dir, "corrupt_multi.bin")

        with self.assertRaises(DownloadError) as ctx:
            HttpEngine().download(
                self._url("corrupt_multi.bin"),
                dest_multi,
                connections=4,
                checksum=bad_sha,
                checksum_type="sha256",
            )
        err = ctx.exception
        qpath = getattr(err, "quarantine_path", None)
        self.assertIsNotNone(qpath, f"expected quarantine_path on error: {err}")
        self.assertFalse(os.path.exists(dest_multi), "corrupt file must not be placed at dest")
        self.assertTrue(os.path.isfile(qpath), f"quarantined file missing: {qpath}")
        self.assertEqual(os.path.dirname(os.path.abspath(qpath)), os.path.abspath(out_dir))
        with open(qpath, "rb") as f:
            self.assertEqual(f.read(), payload)
        self.assertEqual(getattr(err, "actual", None), actual_sha)

        # Single-stream payload (< 128 KiB) through DownloadManager
        small = b"SMALL-CORRUPT-PAYLOAD" * 50
        with open(os.path.join(self.www, "corrupt_single.bin"), "wb") as f:
            f.write(small)

        dl = os.path.join(self.tmp, "dl")
        os.makedirs(dl, exist_ok=True)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(self.tmp, "q.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        mgr.start()
        self.addCleanup(mgr.stop)

        job = mgr.add(
            self._url("corrupt_single.bin"),
            dest_dir=dl,
            connections=1,
            checksum=bad_sha,
            checksum_type="sha256",
        )
        mgr.wait([job.id], timeout=15)
        done = mgr.get(job.id)
        self.assertEqual(done.status, Status.FAILED)
        self.assertFalse(os.path.exists(done.dest), "dest must not exist after checksum mismatch")
        qinfo = (done.meta or {}).get("quarantine")
        self.assertIsInstance(qinfo, dict, f"missing quarantine metadata: {done.meta}")
        self.assertTrue(os.path.isfile(qinfo["path"]))
        with open(qinfo["path"], "rb") as f:
            self.assertEqual(f.read(), small)
        evs = [e["type"] for e in mgr.store.list_events(50) if e.get("job_id") == job.id]
        self.assertIn("job.quarantined", evs)

    def test_ratelimiter_lowering_rate_below_chunk_does_not_livelock(self):
        lim = RateLimiter(rate=64_000)
        # Drain allowance, then acquire(64000) while another thread drops rate to 16000 B/s
        lim.allowance = 0.0
        finished = threading.Event()

        def _acq():
            ok = lim.acquire(16_000)
            if ok:
                finished.set()

        t = threading.Thread(target=_acq, daemon=True)
        t.start()
        time.sleep(0.05)
        lim.set_rate(8_000)  # capacity (8000) is now strictly smaller than requested 16000!
        self.assertTrue(finished.wait(timeout=3.5), "RateLimiter livelocked after lowering rate below chunk size")

    def test_duplicate_match_does_not_leak_across_different_dest_dirs(self):
        data = b"hello-dup"
        with open(os.path.join(self.www, "dup.bin"), "wb") as f:
            f.write(data)
        dir_a = os.path.join(self.tmp, "dir_a")
        dir_b = os.path.join(self.tmp, "dir_b")
        os.makedirs(dir_a)
        os.makedirs(dir_b)
        mgr = DownloadManager(download_dir=dir_a, db_path=os.path.join(self.tmp, "dup.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)

        out_a = mgr.fetch(self._url("dup.bin"), dest_dir=dir_a, on_duplicate="smart")
        self.assertTrue(os.path.abspath(out_a).startswith(os.path.abspath(dir_a) + os.sep))

        out_b = mgr.fetch(self._url("dup.bin"), dest_dir=dir_b, on_duplicate="smart")
        self.assertTrue(
            os.path.abspath(out_b).startswith(os.path.abspath(dir_b) + os.sep),
            f"duplicate match leaked out of dir_b into: {out_b}",
        )

    def test_scheduler_next_fire_interval_is_o1_for_old_last_fired(self):
        now = datetime.datetime(2026, 12, 18, 12, 0, 0, tzinfo=datetime.timezone.utc)
        sched = Schedule(kind="interval", interval_seconds=1, last_fired=now.timestamp() - 8_000_000.0, enabled=True)
        t0 = time.monotonic()
        nf = next_fire(sched, now)
        dt = time.monotonic() - t0
        self.assertIsNotNone(nf)
        self.assertGreater(nf, now)
        self.assertLess(dt, 0.05, f"next_fire took too long ({dt:.3f}s) — O(N) loop DoS")

    def test_sanitize_filename_removes_multi_dots_and_trailing_dots_after_truncation(self):
        self.assertNotIn("..", sanitize_filename("a...b....c"))
        long_bad = ("a" * 253) + ".. .  " + "x" * 20
        cleaned = sanitize_filename(long_bad)
        self.assertLessEqual(len(cleaned), 255)
        self.assertFalse(cleaned.endswith((".", " ")), f"trailing dot/space left: {cleaned!r}")

    def test_socks4a_rejects_ipv6_literal(self):
        fake_sock = mock.MagicMock()
        with mock.patch("opendl.core.net.socket.create_connection", return_value=fake_sock):
            with self.assertRaises(OSError):
                open_socks4a_socket("2001:db8::1", 80, "127.0.0.1", 1080)
        fake_sock.sendall.assert_not_called()

    def test_is_loopback_host_rejects_unspecified_addresses(self):
        self.assertFalse(is_loopback_host("0.0.0.0"))
        self.assertFalse(is_loopback_host("::"))
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertTrue(is_loopback_host("localhost"))

    def test_parse_bytes_rejects_non_finite_values(self):
        for bad in ("inf", "-inf", "nan", float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                parse_bytes(bad)

    def test_redirect_handler_blocks_non_http_schemes_without_guard(self):
        from urllib.error import HTTPError
        handler = _SafeRedirectHandler("http://example.com/start", guard=None)
        req = mock.MagicMock()
        req.full_url = "http://example.com/start"
        with self.assertRaises(HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "ftp://example.com/evil")
        self.assertEqual(handler.blocked_target, "ftp://example.com/evil")

    def test_failed_zero_byte_job_avg_speed_is_none(self):
        j = Job(url="http://example.com/a", total=10_000, downloaded=0, status=Status.FAILED, started=100.0, finished=105.0)
        self.assertIsNone(j.avg_speed)

    def test_remove_empty_dest_does_not_delete_cwd_dot_part(self):
        old_cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            sentinel = os.path.join(self.tmp, ".part")
            with open(sentinel, "wb") as f:
                f.write(b"keep-me")
            mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "r.db"))
            self.addCleanup(mgr.store.close)
            j = Job(url="http://example.com/x", dest="", status=Status.FAILED)
            mgr.store.upsert_job(j)
            mgr.remove(j.id, purge=True)
            self.assertTrue(os.path.exists(sentinel), "remove() deleted ./.part in CWD!")
        finally:
            os.chdir(old_cwd)

    def test_shared_queue_bandwidth_pool_caps_higher_job_limit(self):
        payload = b"Q" * 40_000
        with open(os.path.join(self.www, "qcap.bin"), "wb") as f:
            f.write(payload)
        dl = os.path.join(self.tmp, "qdl")
        os.makedirs(dl)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(self.tmp, "pool.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        mgr.add_queue(Queue(name="slowq", concurrency=2, speed_limit=30_000))
        mgr.start()
        self.addCleanup(mgr.stop)

        t0 = time.monotonic()
        # Job asks for 500 KB/s, but queue cap is 30 KB/s — must still respect queue cap!
        j = mgr.add(self._url("qcap.bin"), queue="slowq", speed_limit=500_000, connections=1)
        ok = mgr.wait([j.id], timeout=15)
        dt = time.monotonic() - t0
        self.assertTrue(ok)
        # 40 KB at 30 KB/s takes at least ~0.25s beyond initial burst, wait: initial burst capacity == 30_000 -> remaining 10_000 takes ~0.33s!
        self.assertGreaterEqual(dt, 0.25, f"job bypassed lower queue cap (finished in {dt:.3f}s)")


if __name__ == "__main__":
    unittest.main()
