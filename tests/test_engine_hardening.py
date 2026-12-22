"""Tests for P0/P1/P2 download-manager failure scenarios and public-release hardening."""
from __future__ import annotations

import gzip
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from opendl.core import DownloadManager
from opendl.core.errors import DownloadError
from opendl.core.fsutil import (
    AsyncFileWriter,
    fit_path_for_os,
    is_permanent_disk_error,
    replace_with_retry,
)
from opendl.core.model import Job, Status
from opendl.core.net import normalize_iri
from opendl.core.probe import _filename_from_headers, probe
from opendl.engine.hls import HlsEngine, parse_m3u8
from opendl.engine.http import HttpEngine, _etags_compatible


def _serve(handler_cls):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


class TestEnginePublicReleaseHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-hardening-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    # ---- P0 #2: Refreshed signed URL preserves .part progress ----
    def test_refresh_expired_url_preserves_partial_progress(self):
        payload = bytes((i * 19) % 251 for i in range(256 * 1024))
        ranges_seen = []

        class SignedHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                if "fresh" not in self.path:
                    self.send_response(403)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                if "fresh" not in self.path:
                    self.send_response(403)
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                ranges_seen.append(rng)
                start = 0
                if rng and rng.startswith("bytes="):
                    start = int(rng[6:].split("-")[0] or 0)
                    body = payload[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.end_headers()
                    self.wfile.write(payload)

        srv, port = _serve(SignedHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        dest = os.path.join(self.tmp, "big.bin")
        half = len(payload) // 2
        # Seed existing 50% downloaded .part + .opendl from the expired URL
        with open(dest + ".part", "wb") as f:
            f.write(payload[:half] + b"\x00" * (len(payload) - half))
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({
                "version": 2,
                "url": f"http://127.0.0.1:{port}/dl?sig=expired",
                "final_url": f"http://127.0.0.1:{port}/dl?sig=expired",
                "total": len(payload),
                "spans": [[0, half, half - 1], [half, 0, len(payload) - 1]],
            }, f)

        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "ref.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        self.addCleanup(mgr.stop)
        job = Job(
            url=f"http://127.0.0.1:{port}/dl?sig=expired",
            filename="big.bin",
            dest=dest,
            status=Status.FAILED,
            total=len(payload),
            downloaded=half,
            connections=2,
            error="HTTP 403",
        )
        mgr.store.upsert_job(job)
        mgr.start()
        self.assertTrue(mgr.refresh(job.id, f"http://127.0.0.1:{port}/dl?sig=fresh"))
        self.assertTrue(mgr.wait([job.id], timeout=10))
        self.assertEqual(mgr.get(job.id).status, Status.COMPLETED)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), payload)
        # Must NOT have re-requested byte 0!
        self.assertTrue(any(r and r.startswith(f"bytes={half}-") for r in ranges_seen), f"got {ranges_seen}")
        self.assertFalse(any(r == "bytes=0-" for r in ranges_seen), f"should not restart from 0: {ranges_seen}")

    # ---- P0 #3: Captive portal / login HTML page must NOT wipe .part or save as completed .zip ----
    def test_captive_portal_html_guard_protects_binary_and_partial(self):
        class PortalHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                body = b"<html><body>Please sign in to Wi-Fi</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()

            def do_GET(self):
                body = b"<html><body>Please sign in to Wi-Fi</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv, port = _serve(PortalHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        dest = os.path.join(self.tmp, "archive.zip")
        with open(dest + ".part", "wb") as f:
            f.write(b"PK\x03\x04partial-zip-bytes")
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({"version": 2, "url": f"http://127.0.0.1:{port}/archive.zip", "total": 999999, "spans": [[0, 21, 999998]]}, f)

        with self.assertRaises(DownloadError) as ctx:
            HttpEngine().download(f"http://127.0.0.1:{port}/archive.zip", dest, connections=2, retries=2)
        self.assertIn("HTML", str(ctx.exception))
        # Partial progress MUST remain untouched!
        with open(dest + ".part", "rb") as f:
            self.assertEqual(f.read(), b"PK\x03\x04partial-zip-bytes")
        self.assertFalse(os.path.exists(dest))

    # ---- P0 #4: Antivirus/Defender sharing violation retry ----
    def test_replace_with_retry_handles_windows_sharing_violation(self):
        src = os.path.join(self.tmp, "a.part")
        dst = os.path.join(self.tmp, "a.exe")
        with open(src, "wb") as f:
            f.write(b"exe-bytes")
        real_replace = os.replace
        calls = [0]

        def flaky_replace(s, d):
            calls[0] += 1
            if calls[0] <= 2:
                err = OSError("The process cannot access the file because it is being used by another process")
                err.winerror = 32  # type: ignore[attr-defined]
                raise err
            return real_replace(s, d)

        with mock.patch("opendl.core.fsutil.os.name", "nt"), mock.patch("opendl.core.fsutil.os.replace", side_effect=flaky_replace):
            replace_with_retry(src, dst, retries=6, delay=0.005, max_wait=2.0)
        self.assertEqual(calls[0], 3)
        self.assertTrue(os.path.isfile(dst))

    # ---- P0 #5: Windows MAX_PATH fitting + WinError permanent disk errors ----
    def test_fit_path_for_os_preserves_double_extension_and_limits_length(self):
        deep_dir = os.path.join(self.tmp, "a" * 35, "b" * 35)
        long_fn = "very-long-release-name-" * 10 + ".tar.gz"
        fitted = fit_path_for_os(deep_dir, long_fn, reserve_suffix=44, force_limit=True)
        self.assertTrue(fitted.endswith(".tar.gz"))
        self.assertLessEqual(len(os.path.abspath(os.path.join(deep_dir, fitted))) + 44, 255)

        win_full = OSError("disk full")
        win_full.winerror = 112  # type: ignore[attr-defined]
        self.assertTrue(is_permanent_disk_error(win_full))

    # ---- P0 #1: Flush failure must NOT write corrupt .opendl claiming RAM spans are on disk ----
    def test_multi_flush_failure_does_not_commit_stale_metadata(self):
        payload = b"Z" * (200 * 1024)

        class RangeHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                start = int(rng[6:].split("-")[0]) if (rng and rng.startswith("bytes=")) else 0
                body = payload[start:]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(payload)-1}/{len(payload)}")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                self.wfile.write(body)

        srv, port = _serve(RangeHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        dest = os.path.join(self.tmp, "flushfail.bin")
        real_flush = AsyncFileWriter.flush
        flush_calls = [0]

        def failing_flush(self_w, timeout=None):
            flush_calls[0] += 1
            if flush_calls[0] >= 2:
                err = OSError(28, "No space left on device")
                raise err
            return real_flush(self_w, timeout=timeout)

        with mock.patch.object(AsyncFileWriter, "flush", failing_flush):
            with self.assertRaises(DownloadError):
                HttpEngine().download(f"http://127.0.0.1:{port}/flushfail.bin", dest, connections=2, retries=0)
        # Initial snapshot at 0 bytes was written before data; failing flush MUST NOT commit 200KB done!
        if os.path.exists(dest + ".opendl"):
            with open(dest + ".opendl", encoding="utf-8") as f:
                snap = json.load(f)
            done_saved = sum(int(sp[1]) for sp in snap.get("spans") or [])
            self.assertEqual(done_saved, 0)

    # ---- P0 #6: HLS .hls-parts cleanup + telemetry + live playlist detection ----
    def test_hls_progress_telemetry_live_detect_and_remove_cleans_hls_parts(self):
        seg_data = b"0123456789ABCDEF" * 64

        class HlsHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.endswith(".m3u8"):
                    pl = "#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2.0,\nseg0.ts\n#EXTINF:2.0,\nseg1.ts\n#EXT-X-ENDLIST\n".encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(pl)))
                    self.end_headers()
                    self.wfile.write(pl)
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(seg_data)))
                    self.end_headers()
                    self.wfile.write(seg_data)

        live_parsed = parse_m3u8("#EXTM3U\n#EXTINF:2.0,\na.ts\n", "https://ex.com/live.m3u8")
        self.assertTrue(live_parsed["is_live"])

        srv, port = _serve(HlsHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        prog_totals = []
        tele_snaps = []
        dest = os.path.join(self.tmp, "vod.ts")
        HlsEngine().download(
            f"http://127.0.0.1:{port}/vod.m3u8",
            dest,
            connections=2,
            progress=lambda d, t: prog_totals.append((d, t)),
            on_telemetry=lambda s: tele_snaps.append(s),
        )
        self.assertTrue(any(t > 0 for _d, t in prog_totals), f"HLS must report estimated total > 0, got {prog_totals}")
        self.assertTrue(any(s.get("mode") == "hls" for s in tele_snaps))

        # Verify manager.remove cleans up leftover .hls-parts!
        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "hls.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        j = Job(url="https://ex.com/v.m3u8", filename="v.ts", dest=os.path.join(self.tmp, "v.ts"), status=Status.PAUSED)
        mgr.store.upsert_job(j)
        hls_dir = j.dest + ".hls-parts"
        os.makedirs(hls_dir, exist_ok=True)
        with open(os.path.join(hls_dir, "000000.seg"), "wb") as f:
            f.write(b"seg")
        mgr.remove(j.id)
        self.assertFalse(os.path.exists(hls_dir))

    # ---- P1 #7: Content-Encoding: gzip transparent decompression ----
    def test_gzip_content_encoding_decompresses_cleanly_without_size_mismatch_delete(self):
        plain = b"hello-opendl-decompressed-content-" * 300
        gz = gzip.compress(plain)

        class GzipHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(gz)))
                self.end_headers()
                self.wfile.write(gz)

        srv, port = _serve(GzipHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        dest = os.path.join(self.tmp, "data.txt")
        HttpEngine().download(f"http://127.0.0.1:{port}/data.txt", dest, connections=2, retries=0)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), plain)

    # ---- P1 #11: Redirect cookie jar & redirect loop detection ----
    def test_redirect_cookie_jar_and_loop_detection(self):
        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/loop-a":
                    self.send_response(302)
                    self.send_header("Location", "/loop-b")
                    self.end_headers()
                elif self.path == "/loop-b":
                    self.send_response(302)
                    self.send_header("Location", "/loop-a")
                    self.end_headers()
                elif self.path == "/step1":
                    self.send_response(302)
                    self.send_header("Set-Cookie", "dl_gate=ok123; Path=/")
                    self.send_header("Location", "/step2")
                    self.end_headers()
                elif self.path == "/step2":
                    if "dl_gate=ok123" not in (self.headers.get("Cookie") or ""):
                        self.send_response(403)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Length", "7")
                    self.end_headers()
                    self.wfile.write(b"COOKIES")

        srv, port = _serve(RedirectHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        dest = os.path.join(self.tmp, "cookie.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/step1", dest, connections=1, retries=0)
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), b"COOKIES")

        with self.assertRaises(DownloadError) as ctx:
            HttpEngine().download(f"http://127.0.0.1:{port}/loop-a", os.path.join(self.tmp, "loop.bin"), connections=1, retries=0)
        self.assertIn("redirect loop", str(ctx.exception))

    # ---- P1 #12 & P2 #18: IRI normalization, RFC 5987/2047 Content-Disposition, MIME ext ----
    def test_iri_normalization_and_filename_header_parsing(self):
        norm = normalize_iri("https://example.com/files/my movie [1080p] %20 100% فارسی.mkv")
        self.assertNotIn(" ", norm)
        self.assertNotIn("[", norm)
        self.assertIn("%20", norm)
        self.assertNotIn("%2520", norm)  # no double encoding!
        self.assertIn("100%25", norm)

        fn1 = _filename_from_headers({"Content-Disposition": "attachment; filename*=iso-8859-1''caf%E9.zip"}, "https://ex.com/x")
        self.assertEqual(fn1, "café.zip")
        fn2 = _filename_from_headers({"Content-Disposition": 'attachment; filename="=?UTF-8?B?dGVzdC56aXA=?="'}, "https://ex.com/x")
        self.assertEqual(fn2, "test.zip")
        fn3 = _filename_from_headers({"Content-Disposition": "attachment; filename=My Report 2026.pdf"}, "https://ex.com/x")
        self.assertEqual(fn3, "My Report 2026.pdf")
        fn4 = _filename_from_headers({"Content-Type": "application/pdf; charset=binary"}, "https://ex.com/download?id=9")
        self.assertEqual(fn4, "download.pdf")

    # ---- P1 #15 & #17: Weak ETag tolerance, 0-byte 416 file, and unknown-size single-stream telemetry ----
    def test_zero_byte_416_and_chunked_stream_telemetry_and_weak_etag(self):
        self.assertTrue(_etags_compatible('W/"v1"', 'W/"v2"', old_lm="Mon, 01 Jan 2026 00:00:00 GMT", new_lm="Mon, 01 Jan 2026 00:00:00 GMT", total_ok=True))
        self.assertFalse(_etags_compatible('"v1"', '"v2"', old_lm="Mon", new_lm="Mon", total_ok=True))

        class EdgeHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_HEAD(self):
                if self.path == "/zero.bin":
                    self.send_response(405)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

            def do_GET(self):
                if self.path == "/zero.bin":
                    if self.headers.get("Range"):
                        self.send_response(416)
                        self.send_header("Content-Range", "bytes */0")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    else:
                        self.send_response(200)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                elif self.path == "/chunked.zip":
                    self.send_response(200)
                    self.send_header("Transfer-Encoding", "chunked")
                    self.send_header("Content-Type", "application/zip")
                    self.end_headers()
                    for chunk in (b"PK\x03\x04" + b"a" * 8000, b"b" * 8000):
                        self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.write(b"0\r\n\r\n")

        srv, port = _serve(EdgeHandler)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        # 1) Probe + download genuine 0-byte file
        pinfo = probe(f"http://127.0.0.1:{port}/zero.bin", retries=0)
        self.assertEqual(pinfo.size, 0)
        zdest = os.path.join(self.tmp, "zero.bin")
        HttpEngine().download(f"http://127.0.0.1:{port}/zero.bin", zdest, connections=4, retries=0)
        self.assertTrue(os.path.isfile(zdest))
        self.assertEqual(os.path.getsize(zdest), 0)

        # 2) Chunked unknown-size stream emits live telemetry with spans (never empty!)
        snaps = []
        cdest = os.path.join(self.tmp, "chunked.zip")
        HttpEngine().download(
            f"http://127.0.0.1:{port}/chunked.zip",
            cdest,
            connections=4,
            retries=0,
            on_telemetry=lambda s: snaps.append(s),
        )
        self.assertEqual(os.path.getsize(cdest), 16004)
        self.assertTrue(any(s.get("mode") == "stream_unknown" and len(s.get("spans") or []) == 1 for s in snaps), f"got {snaps}")
        self.assertTrue(any(s.get("active_connections") == 1 and s.get("max_connections") == 4 for s in snaps))


if __name__ == "__main__":
    unittest.main()
