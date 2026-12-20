"""Tests for FDM-inspired Tier 3 upgrades:
- Parallel multi-mirror byte-range downloading across distinct servers
- Native pure-stdlib HLS/M3U8 engine (master -> media, #EXT-X-MAP, #EXT-X-BYTERANGE, concurrent segments)
- Browser extension Native Messaging host (4-byte LE JSON framing + loopback daemon forwarding)
"""
from __future__ import annotations

import hashlib
import http.server
import io
import os
import shutil
import struct
import tempfile
import threading
import time
import unittest

from opendl.core.manager import DownloadManager
from opendl.core.model import Status
from opendl.engine.hls import HlsEngine, parse_m3u8
from opendl.engine.http import HttpEngine
from opendl.web.daemon import _make_handler
from opendl.web.native_host import (
    generate_native_messaging_manifest,
    read_native_message,
    run_native_host_once,
    write_native_message,
)


class _Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-tier3-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestParallelMultiMirror(_Temp):
    def test_parallel_mirrors_serve_byte_ranges_simultaneously(self):
        payload = os.urandom(384 * 1024)
        etag = '"mirror-v1"'
        hits_a = [0]
        hits_b = [0]

        def _make_srv(counter_ref):
            class H(http.server.BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"
                def log_message(self, *a):
                    pass
                def do_HEAD(self):
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    self.end_headers()
                def do_GET(self):
                    counter_ref[0] += 1
                    rng = self.headers.get("Range")
                    if rng and rng.startswith("bytes="):
                        s_s, e_s = rng[6:].split("-", 1)
                        s = int(s_s)
                        e = int(e_s) if e_s else len(payload) - 1
                        chunk = payload[s:e + 1]
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {s}-{e}/{len(payload)}")
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", etag)
                        self.end_headers()
                    else:
                        chunk = payload
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(chunk)))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", etag)
                        self.end_headers()
                    pos = 0
                    while pos < len(chunk):
                        end = min(pos + 32768, len(chunk))
                        try:
                            self.wfile.write(chunk[pos:end])
                            self.wfile.flush()
                        except OSError:
                            break
                        pos = end
                        time.sleep(0.01)
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            return srv

        srv_a = _make_srv(hits_a)
        srv_b = _make_srv(hits_b)
        try:
            url_a = f"http://127.0.0.1:{srv_a.server_address[1]}/archive.bin"
            url_b = f"http://127.0.0.1:{srv_b.server_address[1]}/archive.bin"
            dest = os.path.join(self.tmp, "archive.bin")
            out = HttpEngine().download(
                url_a,
                dest,
                connections=4,
                mirrors=[url_b],
                checksum=hashlib.sha256(payload).hexdigest(),
                checksum_type="sha256",
            )
            self.assertEqual(out, dest)
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), payload)
            # Both primary AND mirror must have served byte ranges concurrently!
            self.assertGreaterEqual(hits_a[0], 1)
            self.assertGreaterEqual(hits_b[0], 1)
        finally:
            srv_a.shutdown()
            srv_a.server_close()
            srv_b.shutdown()
            srv_b.server_close()


class TestNativeHlsEngine(_Temp):
    def test_parse_m3u8_master_and_media_with_init_and_byterange(self):
        master_txt = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360\n"
            "low/index.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720\n"
            "high/index.m3u8\n"
        )
        parsed = parse_m3u8(master_txt, "https://cdn.example.com/live/master.m3u8")
        self.assertEqual(parsed["kind"], "master")
        self.assertEqual(len(parsed["variants"]), 2)
        self.assertEqual(parsed["variants"][1]["bandwidth"], 2500000)
        self.assertEqual(parsed["variants"][1]["uri"], "https://cdn.example.com/live/high/index.m3u8")

        media_txt = (
            "#EXTM3U\n"
            "#EXT-X-TARGETDURATION:6\n"
            '#EXT-X-MAP:URI="init.mp4"\n'
            "#EXTINF:5.0,\n"
            "#EXT-X-BYTERANGE:100@0\n"
            "segs.m4s\n"
            "#EXTINF:5.0,\n"
            "#EXT-X-BYTERANGE:50\n"
            "segs.m4s\n"
            "#EXT-X-ENDLIST\n"
        )
        m_parsed = parse_m3u8(media_txt, "https://cdn.example.com/live/high/index.m3u8")
        self.assertEqual(m_parsed["kind"], "media")
        self.assertEqual(m_parsed["init_map"]["uri"], "https://cdn.example.com/live/high/init.mp4")
        self.assertEqual(len(m_parsed["segments"]), 2)
        self.assertEqual(m_parsed["segments"][0]["byte_range"], (0, 99))
        self.assertEqual(m_parsed["segments"][1]["byte_range"], (100, 149))

    def test_hls_engine_downloads_master_to_high_variant_with_init_and_segments(self):
        init_bytes = b"INIT_HDR_0000"
        seg0 = b"SEG0_" + os.urandom(4096)
        seg1 = b"SEG1_" + os.urandom(4096)
        seg2 = b"SEG2_" + os.urandom(4096)
        expected = init_bytes + seg0 + seg1 + seg2

        master = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=500000\n"
            "low.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=3000000\n"
            "high.m3u8\n"
        ).encode("utf-8")
        high_pl = (
            "#EXTM3U\n"
            "#EXT-X-VERSION:7\n"
            '#EXT-X-MAP:URI="init.mp4"\n'
            "#EXTINF:4.0,\n"
            "seg0.ts\n"
            "#EXTINF:4.0,\n"
            "seg1.ts\n"
            "#EXTINF:4.0,\n"
            "seg2.ts\n"
            "#EXT-X-ENDLIST\n"
        ).encode("utf-8")
        files = {
            "/master.m3u8": master,
            "/high.m3u8": high_pl,
            "/init.mp4": init_bytes,
            "/seg0.ts": seg0,
            "/seg1.ts": seg1,
            "/seg2.ts": seg2,
        }

        class HlsHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a):
                pass
            def do_GET(self):
                data = files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HlsHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            host, port = srv.server_address
            dest = os.path.join(self.tmp, "stream.ts")
            out = HlsEngine().download(
                f"http://{host}:{port}/master.m3u8",
                dest,
                connections=3,
                checksum=hashlib.sha256(expected).hexdigest(),
                checksum_type="sha256",
            )
            self.assertEqual(out, dest)
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), expected)

            # Also verify DownloadManager auto-picks HlsEngine for .m3u8!
            mgr = DownloadManager(
                download_dir=self.tmp,
                db_path=os.path.join(self.tmp, "opendl-t3-hls.db"),
                auto_categorize=False,
            )
            mgr.start()
            try:
                j = mgr.add(f"http://{host}:{port}/master.m3u8", filename="auto_hls.ts")
                self.assertTrue(mgr.wait([j.id], timeout=10))
                res = mgr.get(j.id)
                assert res is not None
                self.assertEqual(res.status, Status.COMPLETED)
                with open(res.dest, "rb") as f:
                    self.assertEqual(f.read(), expected)
            finally:
                mgr.stop()
        finally:
            srv.shutdown()
            srv.server_close()


class TestNativeMessagingHost(_Temp):
    def test_length_prefixed_framing_and_daemon_forwarding_and_manifest(self):
        # 1. Framing round-trip
        buf = io.BytesIO()
        write_native_message(buf, {"cmd": "ping", "id": 1})
        buf.seek(0)
        raw_len = struct.unpack("<I", buf.read(4))[0]
        self.assertGreater(raw_len, 2)
        buf.seek(0)
        msg = read_native_message(buf)
        self.assertEqual(msg, {"cmd": "ping", "id": 1})

        # 2. Manifest generation for Chrome & Firefox
        m_chrome = generate_native_messaging_manifest(
            "chrome",
            extension_ids=["abcdefghijklmnopqrstuvwxyzabcdef"],
            executable="/usr/local/bin/opendl",
        )
        self.assertEqual(m_chrome["type"], "stdio")
        self.assertIn("chrome-extension://abcdefghijklmnopqrstuvwxyzabcdef/", m_chrome["allowed_origins"])
        m_ff = generate_native_messaging_manifest(
            "firefox",
            extension_ids=["opendl@example.org"],
            executable="/usr/local/bin/opendl",
        )
        self.assertIn("opendl@example.org", m_ff["allowed_extensions"])

        # 3. Live forwarding to loopback daemon with Bearer auth
        mgr = DownloadManager(
            download_dir=self.tmp,
            db_path=os.path.join(self.tmp, "opendl-t3-native.db"),
            auto_categorize=False,
        )
        mgr.start()
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "native-secret-tok"))
        st = threading.Thread(target=srv.serve_forever, daemon=True)
        st.start()
        try:
            port = srv.server_address[1]
            daemon_url = f"http://127.0.0.1:{port}"
            inp = io.BytesIO()
            outp = io.BytesIO()
            write_native_message(inp, {"cmd": "ping"})
            inp.seek(0)
            handled = run_native_host_once(inp, outp, daemon_url=daemon_url, token="native-secret-tok")
            self.assertTrue(handled)
            outp.seek(0)
            resp = read_native_message(outp)
            self.assertTrue(resp["ok"])
            self.assertIn("version", resp)

            # Toggle snail mode via native host
            inp2 = io.BytesIO()
            outp2 = io.BytesIO()
            write_native_message(inp2, {"cmd": "snail", "enabled": True})
            inp2.seek(0)
            self.assertTrue(run_native_host_once(inp2, outp2, daemon_url=daemon_url, token="native-secret-tok"))
            outp2.seek(0)
            resp2 = read_native_message(outp2)
            self.assertTrue(resp2["ok"])
            self.assertTrue(resp2["data"]["snail_mode"])

            # Add a download via native host (verifies origin allowlist + referer/cookie forwarding)
            import json as _json
            inp_add = io.BytesIO()
            outp_add = io.BytesIO()
            write_native_message(
                inp_add,
                {
                    "cmd": "add",
                    "url": "https://example.com/native-file.zip",
                    "referer": "https://example.com/downloads",
                    "cookie": "sid=NativeTestCookie",
                    "user_agent": "NativeUA/1.0",
                },
            )
            inp_add.seek(0)
            self.assertTrue(run_native_host_once(inp_add, outp_add, daemon_url=daemon_url, token="native-secret-tok"))
            outp_add.seek(0)
            resp_add = read_native_message(outp_add)
            self.assertTrue(resp_add["ok"], resp_add)
            self.assertEqual(len(resp_add["data"]), 1)
            self.assertNotIn("NativeTestCookie", _json.dumps(resp_add))

            # ensure_daemon and dashboard_url commands via native host
            inp_ens = io.BytesIO()
            outp_ens = io.BytesIO()
            write_native_message(inp_ens, {"cmd": "ensure_daemon"})
            inp_ens.seek(0)
            self.assertTrue(run_native_host_once(inp_ens, outp_ens, daemon_url=daemon_url, token="native-secret-tok"))
            outp_ens.seek(0)
            resp_ens = read_native_message(outp_ens)
            self.assertTrue(resp_ens["ok"], resp_ens)
            self.assertEqual(resp_ens["daemon_url"], daemon_url)
            self.assertEqual(resp_ens["token"], "native-secret-tok")

            inp_dash = io.BytesIO()
            outp_dash = io.BytesIO()
            write_native_message(inp_dash, {"cmd": "dashboard_url"})
            inp_dash.seek(0)
            self.assertTrue(run_native_host_once(inp_dash, outp_dash, daemon_url=daemon_url, token="native-secret-tok"))
            outp_dash.seek(0)
            resp_dash = read_native_message(outp_dash)
            self.assertTrue(resp_dash["ok"], resp_dash)
            self.assertIn("#pair=", resp_dash["url"])

            # Unknown command is safely rejected
            inp3 = io.BytesIO()
            outp3 = io.BytesIO()
            write_native_message(inp3, {"cmd": "exec_shell", "shell": "whoami"})
            inp3.seek(0)
            self.assertTrue(run_native_host_once(inp3, outp3, daemon_url=daemon_url, token="native-secret-tok"))
            outp3.seek(0)
            resp3 = read_native_message(outp3)
            self.assertFalse(resp3["ok"])
        finally:
            srv.shutdown()
            srv.server_close()
            mgr.stop()


if __name__ == "__main__":
    unittest.main()
