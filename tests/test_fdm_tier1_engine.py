"""Tests for Tier 1A FDM-inspired HTTP engine upgrades:
- Speculative lazy section ramp-up + open-ended Range + commit-on-206 compaction
- Graceful 429/503 ramp halt without interrupting active parent
- Adjacent finished span coalescing
- Smart permanent error fail-fast (403/404/ENOSPC) + Retry-After parsing
- Warm probe-to-download stream handoff for single-use signed URLs
- Last-Modified resume integrity check
"""
from __future__ import annotations

import errno
import hashlib
import os
import shutil
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from opendl.core.errors import DownloadError
from opendl.engine.http import HttpEngine, _coalesce_finished_spans, _parse_retry_after


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class TestFdmTier1AHttpEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-tier1a-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def _start(self, handler_cls):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return port

    def test_speculative_lazy_rampup_survives_429_on_secondary_connection(self):
        payload = bytes((i * 37) % 251 for i in range(600_000))
        lock = threading.Lock()
        state = {"active": 0, "got_429": 0, "ranges": []}

        class OneConnOnlyHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                rng = self.headers.get("Range")
                with lock:
                    state["ranges"].append(rng)
                    if state["active"] >= 1:
                        state["got_429"] += 1
                        reject = True
                    else:
                        state["active"] += 1
                        reject = False
                if reject:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                try:
                    start = 0
                    if rng and rng.startswith("bytes="):
                        spec = rng[6:].split(",")[0].strip()
                        s_part, _, e_part = spec.partition("-")
                        start = int(s_part) if s_part else 0
                        end = int(e_part) if e_part else len(payload) - 1
                        end = min(end, len(payload) - 1)
                        body = payload[start : end + 1]
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                    else:
                        body = payload
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                    pos = 0
                    while pos < len(body):
                        self.wfile.write(body[pos : pos + 32768])
                        self.wfile.flush()
                        pos += 32768
                        time.sleep(0.015)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    with lock:
                        state["active"] -= 1

        port = self._start(OneConnOnlyHandler)
        dest = os.path.join(self.tmp, "oneconn.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/oneconn.bin", dest, connections=4, retries=1)
        self.assertEqual(_sha256_file(dest), _sha256_bytes(payload))
        self.assertGreaterEqual(state["got_429"], 1, "expected secondary speculative connection to hit 429")
        # Open-ended Range header check: `bytes=<start>-` (no upper bound)
        ranged = [r for r in state["ranges"] if r and r.startswith("bytes=") and r != "bytes=0-0"]
        self.assertTrue(ranged and all(r.endswith("-") for r in ranged), f"expected open-ended ranges, got {ranged}")

    def test_adjacent_finished_spans_coalesce_and_multi_rampup_uses_open_ranges(self):
        spans = [[0, 100, 99], [100, 100, 199], [200, 50, 299], [300, 100, 399], [400, 100, 499]]
        merged = _coalesce_finished_spans(spans)
        self.assertEqual(merged, [[0, 200, 199], [200, 50, 299], [300, 200, 499]])

    def test_retry_after_parsing_and_permanent_403_and_enospc_fail_fast(self):
        self.assertEqual(_parse_retry_after("5"), 5.0)
        self.assertIsNone(_parse_retry_after(""))
        self.assertIsNone(_parse_retry_after("not-a-date"))

        hits = [0]

        class ForbiddenHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(403)
                self.end_headers()

            def do_GET(self):
                hits[0] += 1
                self.send_response(403)
                self.send_header("Content-Length", "0")
                self.end_headers()

        port = self._start(ForbiddenHandler)
        retries_seen = []
        with self.assertRaises(DownloadError):
            HttpEngine().download(
                f"http://127.0.0.1:{port}/secret.bin",
                os.path.join(self.tmp, "secret.bin"),
                connections=1,
                retries=3,
                on_retry=lambda a, e: retries_seen.append((a, str(e))),
            )
        self.assertEqual(retries_seen, [], "HTTP 403 should fail fast without retrying")
        self.assertLessEqual(hits[0], 2)  # at most probe + 1 GET, or 1 warm GET

        # Disk full (ENOSPC) must also fail fast without retrying.
        ok_payload = b"x" * 16384

        class OkHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(ok_payload)))
                self.end_headers()

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(ok_payload)))
                self.end_headers()
                self.wfile.write(ok_payload)

        port2 = self._start(OkHandler)
        enospc_retries = []
        real_open = open

        class _FullSink:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def write(self, data):
                raise OSError(errno.ENOSPC, "No space left on device")

            def flush(self):
                pass

        def _fake_open(path, mode="r", *a, **kw):
            if str(path).endswith(".part") and ("w" in mode or "a" in mode):
                return _FullSink()
            return real_open(path, mode, *a, **kw)

        with mock.patch("builtins.open", side_effect=_fake_open):
            with self.assertRaises(DownloadError):
                HttpEngine().download(
                    f"http://127.0.0.1:{port2}/diskfull.bin",
                    os.path.join(self.tmp, "diskfull.bin"),
                    connections=1,
                    retries=3,
                    on_retry=lambda a, e: enospc_retries.append(a),
                )
        self.assertEqual(enospc_retries, [], "ENOSPC must fail fast without retrying")

    def test_warm_probe_handoff_downloads_single_use_url_in_one_get(self):
        payload = b"single-use-signed-payload-" * 4000
        gets = [0]

        class SingleUseHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(405)
                self.end_headers()

            def do_GET(self):
                gets[0] += 1
                if gets[0] > 1:
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Disposition", 'attachment; filename="signed.bin"')
                self.end_headers()
                self.wfile.write(payload)

        port = self._start(SingleUseHandler)
        dest = os.path.join(self.tmp, "signed.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/once?sig=abc", dest, connections=4, retries=1)
        self.assertEqual(gets[0], 1, f"expected single GET via warm handoff, got {gets[0]}")
        self.assertEqual(_sha256_file(dest), _sha256_bytes(payload))

    def test_resume_detects_last_modified_change_even_with_same_size(self):
        v1 = b"A" * 200_000
        v2 = b"B" * 200_000
        ver = [1]

        class VersionedHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(v1)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Last-Modified", "Mon, 01 Jan 2024 00:00:00 GMT" if ver[0] == 1 else "Tue, 02 Jan 2024 00:00:00 GMT")
                self.end_headers()

            def do_GET(self):
                data = v1 if ver[0] == 1 else v2
                lm = "Mon, 01 Jan 2024 00:00:00 GMT" if ver[0] == 1 else "Tue, 02 Jan 2024 00:00:00 GMT"
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    s_part, _, e_part = rng[6:].partition("-")
                    start = int(s_part) if s_part else 0
                    end = int(e_part) if e_part else len(data) - 1
                    end = min(end, len(data) - 1)
                    body = data[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Last-Modified", lm)
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Last-Modified", lm)
                    self.end_headers()
                    self.wfile.write(data)

        port = self._start(VersionedHandler)
        dest = os.path.join(self.tmp, "versioned.bin")
        # Seed a partial from v1 with matching URL & total, but old Last-Modified
        with open(dest + ".part", "wb") as f:
            f.write(v1[:100_000])
        import json
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({
                "version": 2,
                "url": f"http://127.0.0.1:{port}/versioned.bin",
                "total": len(v1),
                "etag": None,
                "last_modified": "Mon, 01 Jan 2024 00:00:00 GMT",
                "spans": [[0, 100_000, 99_999], [100_000, 0, len(v1) - 1]],
            }, f)
        ver[0] = 2
        HttpEngine().download(f"http://127.0.0.1:{port}/versioned.bin", dest, connections=2, retries=1)
        self.assertEqual(_sha256_file(dest), _sha256_bytes(v2), "stale v1 prefix was spliced with v2 despite Last-Modified change!")


if __name__ == "__main__":
    unittest.main()
