"""Tests for FDM-inspired Tier 1B upgrades: AsyncFileWriter, 50ms-adaptive
preallocation + sliding-window split placement, and global ConnectionGovernor.
"""
from __future__ import annotations

import errno
import http.server
import os
import shutil
import tempfile
import threading
import time
import unittest

from opendl.core.fsutil import AsyncFileWriter
from opendl.core.manager import DownloadManager
from opendl.core.model import Status
from opendl.core.ratelimit import ConnectionGovernor
from opendl.engine.http import _choose_split_offset


class _Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-tier1b-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestAsyncFileWriterAndPrealloc(_Temp):
    def test_coalesces_contiguous_writes_and_preserves_order(self):
        path = os.path.join(self.tmp, "out.bin")
        with AsyncFileWriter(path, target_size=4096, max_queued_bytes=1024 * 1024) as w:
            # Contiguous sequence at offset 0 and out-of-order range at offset 2048
            w.write(0, b"AAAA")
            w.write(4, b"BBBB")
            w.write(8, b"CCCC")
            w.write(2048, b"ZZZZ")
            w.flush()
            self.assertGreaterEqual(w.allocated_bytes, 4096)

        with open(path, "rb") as f:
            data = f.read()
        self.assertEqual(len(data), 4096)
        self.assertEqual(data[:12], b"AAAABBBBCCCC")
        self.assertEqual(data[2048:2052], b"ZZZZ")

    def test_backpressure_blocks_until_writer_drains(self):
        path = os.path.join(self.tmp, "bp.bin")
        gate = threading.Event()
        orig_write = AsyncFileWriter._write_raw

        def slow_write(self_w, offset: int, payload: bytes) -> None:
            gate.wait(timeout=2.0)
            orig_write(self_w, offset, payload)

        with AsyncFileWriter(path, max_queued_bytes=1024) as w:
            w._write_raw = slow_write.__get__(w, AsyncFileWriter)  # type: ignore[method-assign]
            w.write(0, b"x" * 1024)
            blocked_done = threading.Event()

            def second_writer():
                w.write(1024, b"y" * 512)
                blocked_done.set()

            t = threading.Thread(target=second_writer, daemon=True)
            t.start()
            # Must block while queue is at capacity and writer is paused at gate
            self.assertFalse(blocked_done.wait(0.15))
            gate.set()
            self.assertTrue(blocked_done.wait(2.0))
            w.flush()

        with open(path, "rb") as f:
            got = f.read()
        self.assertEqual(got, b"x" * 1024 + b"y" * 512)

    def test_writer_propagates_enospc_to_caller(self):
        path = os.path.join(self.tmp, "nospace.bin")
        w = AsyncFileWriter(path, max_queued_bytes=65536)

        def fail_enospc(offset: int, payload: bytes) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        w._write_raw = fail_enospc  # type: ignore[method-assign]
        w.write(0, b"hello")
        with self.assertRaises(OSError) as ctx:
            w.flush()
        self.assertEqual(ctx.exception.errno, errno.ENOSPC)
        # Subsequent close/write also cleanly handles error state without hanging
        w.close()

    def test_adaptive_preallocation_doubles_chunk_size_on_fast_disk(self):
        path = os.path.join(self.tmp, "prealloc.bin")
        target = 1024 * 1024  # 1 MiB
        with AsyncFileWriter(path, target_size=target, preallocate=True) as w:
            w.wait_prealloc(timeout=5.0)
            self.assertTrue(w.prealloc_complete)
            self.assertEqual(w.allocated_bytes, target)
            # Started at 128 KiB and doubled at least once on fast local disk
            self.assertGreater(w.max_prealloc_chunk_seen, 128 * 1024)

        self.assertEqual(os.path.getsize(path), target)

    def test_preallocation_aware_split_placement_respects_headroom_and_window(self):
        mb = 1024 * 1024
        total = 500 * mb
        # Preallocation at 100 MiB < cursor (0) + 130 MiB headroom -> wait (None)
        self.assertIsNone(
            _choose_split_offset(0, total - 1, total=total, allocated_bytes=100 * mb, min_split=307200)
        )
        # Preallocation at 160 MiB >= 130 MiB headroom -> cap split at 160 - 30 = 130 MiB (not midpoint 250 MiB)
        off = _choose_split_offset(0, total - 1, total=total, allocated_bytes=160 * mb, min_split=307200)
        self.assertEqual(off, 130 * mb)
        # Preallocation finished (500 MiB == total) -> normal midpoint 250 MiB
        off_full = _choose_split_offset(0, total - 1, total=total, allocated_bytes=total, min_split=307200)
        self.assertEqual(off_full, 250 * mb)


class TestConnectionGovernor(_Temp):
    def test_per_host_and_global_limits_enforced(self):
        gov = ConnectionGovernor(max_per_host=2, max_total=3)
        l1 = gov.try_acquire("example.com", 443, job_id="j1")
        l2 = gov.try_acquire("example.com", 443, job_id="j2")
        self.assertIsNotNone(l1)
        self.assertIsNotNone(l2)
        # 3rd connection to same host is denied even though global limit is 3
        self.assertIsNone(gov.try_acquire("example.com", 443, job_id="j3"))
        # Different host succeeds up to global cap (3)
        l3 = gov.try_acquire("cdn.example.net", 443, job_id="j3")
        self.assertIsNotNone(l3)
        # 4th global connection denied
        self.assertIsNone(gov.try_acquire("other.org", 80, job_id="j4"))
        # Releasing one lease frees both host and global slot (idempotent release)
        assert l1 is not None
        l1.release()
        l1.release()
        l4 = gov.try_acquire("example.com", 443, job_id="j4")
        self.assertIsNotNone(l4)
        for lease in (l2, l3, l4):
            assert lease is not None
            lease.release()
        st = gov.stats()
        self.assertEqual(st["active_total"], 0)
        self.assertEqual(st["active_per_host"], {})

    def test_two_concurrent_jobs_share_global_per_host_cap(self):
        payload_a = os.urandom(384 * 1024)
        payload_b = os.urandom(384 * 1024)
        lock = threading.Lock()
        in_flight = [0]
        peak_in_flight = [0]

        class TrackedHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _body(self):
                return payload_a if "a.bin" in self.path else payload_b

            def do_HEAD(self):
                body = self._body()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                body = self._body()
                with lock:
                    in_flight[0] += 1
                    peak_in_flight[0] = max(peak_in_flight[0], in_flight[0])
                try:
                    rng = self.headers.get("Range")
                    if rng and rng.startswith("bytes="):
                        s_s, e_s = rng[6:].split("-", 1)
                        s = int(s_s)
                        e = int(e_s) if e_s else len(body) - 1
                        chunk = body[s:e + 1]
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {s}-{e}/{len(body)}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                    else:
                        chunk = body
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                    pos = 0
                    while pos < len(chunk):
                        end = min(pos + 32768, len(chunk))
                        self.wfile.write(chunk[pos:end])
                        self.wfile.flush()
                        pos = end
                        time.sleep(0.012)
                except OSError:
                    pass
                finally:
                    with lock:
                        in_flight[0] -= 1

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), TrackedHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            host, port = srv.server_address
            mgr = DownloadManager(
                download_dir=self.tmp,
                db_path=os.path.join(self.tmp, "tier1b.db"),
                max_concurrent=2,
                default_connections=4,
                auto_categorize=False,
            )
            mgr.update_config(max_connections_per_host=3, max_total_connections=6)
            cfg = mgr.get_config()
            self.assertEqual(cfg["max_connections_per_host"], 3)
            self.assertEqual(cfg["max_total_connections"], 6)
            mgr.start()
            try:
                j1 = mgr.add(f"http://{host}:{port}/a.bin", connections=4)
                j2 = mgr.add(f"http://{host}:{port}/b.bin", connections=4)
                self.assertTrue(mgr.wait([j1.id, j2.id], timeout=15))
                r1 = mgr.get(j1.id)
                r2 = mgr.get(j2.id)
                assert r1 is not None and r2 is not None
                self.assertEqual(r1.status, Status.COMPLETED)
                self.assertEqual(r2.status, Status.COMPLETED)
                with open(r1.dest, "rb") as f:
                    self.assertEqual(f.read(), payload_a)
                with open(r2.dest, "rb") as f:
                    self.assertEqual(f.read(), payload_b)
                # 2 jobs each requesting 4 connections (8 total) must NEVER exceed global per-host cap of 3!
                st = mgr.connection_governor.stats()
                self.assertLessEqual(st["peak_total"], 3)
                self.assertGreaterEqual(st["peak_total"], 2)
                self.assertEqual(st["active_total"], 0)
            finally:
                mgr.stop()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
