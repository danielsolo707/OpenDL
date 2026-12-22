"""Tests for unified transfer telemetry, FDM-style 2D block map, error diagnosis, Web Dock, and TUI Progress."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from opendl.core import DownloadManager
from opendl.core.errors import classify_error
from opendl.core.model import Job, Status
from opendl.core.transfer import (
    BLOCK_ACTIVE,
    BLOCK_DONE,
    BLOCK_PARTIAL,
    BLOCK_PENDING,
    BLOCK_PREALLOC,
    BLOCK_RETRYING,
    compute_block_map,
    telemetry_from_disk,
)
from opendl.tui.app import _TuiState, _filtered_jobs, _mgr_config, _settings_rows
from opendl.tui.views import build_rich_renderable
from opendl.web.daemon import _make_handler
from opendl.web.dashboard import render_dashboard

try:
    import rich  # noqa: F401

    _HAS_RICH = True
except ImportError:
    _HAS_RICH = False


def _render_tui_text(mgr, state, width=130, height=34) -> str:
    from rich.console import Console

    rend = build_rich_renderable(
        mgr,
        state,
        mgr_config_fn=_mgr_config,
        filtered_jobs_fn=_filtered_jobs,
        settings_rows_fn=_settings_rows,
        term_width=width,
        term_height=height,
    )
    buf = io.StringIO()
    Console(file=buf, width=width, height=height, force_terminal=False, color_system=None).print(rend)
    return buf.getvalue()


class TestBlockMapAndErrorDiagnosis(unittest.TestCase):
    def test_compute_block_map_multi_spans_active_retrying_prealloc(self):
        # 1000-byte file mapped to 10 blocks of 100 bytes each
        spans = [
            [0, 250, 499, "downloading"],   # bytes 0..249 done -> blocks 0,1 done; block 2 partial/active (cursor=250)
            [500, 100, 999, "retrying"],    # bytes 500..599 done -> block 5 done; block 6 retrying (cursor=600)
        ]
        m = compute_block_map(spans, 1000, 10, allocated_bytes=800)
        self.assertFalse(m["streaming"])
        self.assertEqual(m["total_blocks"], 10)
        self.assertEqual(m["blocks"][0], BLOCK_DONE)
        self.assertEqual(m["blocks"][1], BLOCK_DONE)
        self.assertEqual(m["blocks"][2], BLOCK_ACTIVE)
        self.assertEqual(m["blocks"][3], BLOCK_PREALLOC)
        self.assertEqual(m["blocks"][5], BLOCK_DONE)
        self.assertEqual(m["blocks"][6], BLOCK_RETRYING)
        self.assertEqual(m["blocks"][7], BLOCK_PREALLOC)
        self.assertEqual(m["blocks"][9], BLOCK_PENDING)
        self.assertEqual(m["done_blocks"], 3)

    def test_compute_block_map_unknown_size_streaming(self):
        m = compute_block_map([[0, 12_000_000, -1, "downloading"]], 0, 100, downloaded=12_000_000, mode="stream_unknown")
        self.assertTrue(m["streaming"])
        self.assertGreater(m["done_blocks"], 0)
        self.assertLess(m["done_blocks"], 90)
        self.assertEqual(m["blocks"][m["done_blocks"]], BLOCK_ACTIVE)
        self.assertGreater(m["block_size"], 0)

    def test_compute_block_map_torrent_bitfield_msb_order(self):
        # 0xF0 = 11110000 -> first 4 pieces done, last 4 pending
        m = compute_block_map([], 8000, 8, bitfield_hex="f0", bitfield_pieces=8)
        self.assertEqual(m["blocks"][:4], [BLOCK_DONE] * 4)
        self.assertEqual(m["blocks"][4:], [BLOCK_PENDING] * 4)
        self.assertEqual(m["done_blocks"], 4)

    def test_compute_block_map_completed_and_partial(self):
        m_done = compute_block_map([], 100, 20, completed=True)
        self.assertEqual(m_done["done_blocks"], 20)
        self.assertTrue(all(b == BLOCK_DONE for b in m_done["blocks"]))

        m_part = compute_block_map([[0, 50, 999]], 1000, 10)
        self.assertEqual(m_part["blocks"][0], BLOCK_PARTIAL)
        self.assertAlmostEqual(m_part["fills"][0], 0.5, places=2)

    def test_classify_error_plain_language_categories(self):
        self.assertEqual(classify_error("HTTP 403")["code"], "expired_link")
        self.assertEqual(classify_error("HTTP 410")["action"], "update_url")
        self.assertEqual(classify_error("unexpected HTML page instead of file")["code"], "captive_portal_html")
        self.assertEqual(classify_error("HTTP 407 Proxy Authentication Required")["code"], "proxy_auth")
        self.assertEqual(classify_error("SSL: CERTIFICATE_VERIFY_FAILED")["code"], "tls_error")
        self.assertEqual(classify_error("ENOSPC: No space left on device")["code"], "disk_full")
        self.assertEqual(classify_error("[WinError 32] sharing violation")["code"], "permission_lock")
        self.assertEqual(classify_error("[WinError 206] filename too long")["code"], "path_too_long")
        self.assertEqual(classify_error("getaddrinfo failed")["code"], "dns_offline")
        self.assertEqual(classify_error("checksum mismatch; quarantined")["code"], "checksum_mismatch")
        self.assertEqual(classify_error("encrypted HLS stream (AES-128)")["code"], "hls_encrypted")


class TestWebDockApiAndTuiProgress(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-tele-ui-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_dashboard_bundle_includes_bottom_dock_and_csp_nonce(self):
        html = render_dashboard(nonce="test-nonce-123")
        self.assertIn('<script nonce="test-nonce-123">', html)
        self.assertIn('id="bottomDock"', html)
        self.assertIn('id="dockBlockCanvas"', html)
        self.assertIn('id="dockConnsBody"', html)
        self.assertIn('id="refreshUrlModal"', html)
        self.assertIn("window.OpenDLProgressMap", html)
        self.assertIn("window.OpenDLDock", html)

    def test_daemon_api_exposes_transfer_error_info_and_orphan_cleanup(self):
        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "api.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        j = Job(
            url="https://example.com/archive.zip",
            filename="archive.zip",
            dest=os.path.join(self.tmp, "archive.zip"),
            status=Status.FAILED,
            total=0,
            downloaded=2048,
            error="HTTP 403",
        )
        mgr.store.upsert_job(j)
        # Active job's .part (must NOT be flagged orphan) + genuinely orphaned .part and .hls-parts
        with open(j.dest + ".part", "wb") as f:
            f.write(b"keep" * 512)
        orphan_part = os.path.join(self.tmp, "ghost.bin.part")
        with open(orphan_part, "wb") as f:
            f.write(b"x" * 4096)
        orphan_hls = os.path.join(self.tmp, "ghost.ts.hls-parts")
        os.makedirs(orphan_hls, exist_ok=True)
        with open(os.path.join(orphan_hls, "000000.seg"), "wb") as f:
            f.write(b"y" * 1024)

        token = "tok-tele"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, token))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{port}"
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def _req(path, data=None):
            hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            if data is not None:
                hdrs["X-OpenDL-CSRF"] = "1"
            r = urllib.request.Request(
                url + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers=hdrs,
                method="POST" if data is not None else "GET",
            )
            with urllib.request.urlopen(r, timeout=10) as resp:
                return json.loads(resp.read().decode())

        detail = _req(f"/api/jobs/{j.id}")["data"]
        self.assertIn("transfer", detail)
        self.assertIn("segments", detail)
        self.assertEqual(detail["error_info"]["code"], "expired_link")
        self.assertEqual(detail["transfer"]["mode"], "stream_unknown")

        snap = _req(f"/api/snapshot?job_id={j.id}")["data"]
        self.assertIn("transfer", snap["selected"])

        orph = _req("/api/orphans")["data"]
        self.assertEqual(orph["count"], 2)
        self.assertEqual(orph["total_bytes"], 5120)

        cleaned = _req("/api/orphans/cleanup", {})
        self.assertEqual(cleaned["removed"], 2)
        self.assertFalse(os.path.exists(orphan_part))
        self.assertFalse(os.path.exists(orphan_hls))
        self.assertTrue(os.path.exists(j.dest + ".part"))

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_tui_renders_streaming_progress_grid_conns_and_error_diagnosis(self):
        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "tui.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        j_stream = Job(
            url="https://github.com/u/r/archive/refs/heads/master.zip",
            filename="gesture-canvas-museum-master.zip",
            dest=os.path.join(self.tmp, "gesture-canvas-museum-master.zip"),
            status=Status.ACTIVE,
            total=0,
            downloaded=11_700_000,
            speed=150_000.0,
            connections=4,
        )
        mgr.store.upsert_job(j_stream)
        mgr._live_telemetry[j_stream.id] = {
            "mode": "stream_unknown",
            "total": 0,
            "downloaded": 11_700_000,
            "allocated_bytes": 11_700_000,
            "supports_ranges": False,
            "single_reason": "Server did not send Content-Length (streaming download)",
            "active_connections": 1,
            "max_connections": 4,
            "spans": [[0, 11_700_000, -1, "downloading", 1]],
            "connections": [{
                "id": 1, "state": "downloading", "start": 0, "end": -1,
                "downloaded": 11_700_000, "total": 0, "speed": 150_000.0,
                "host": "codeload.github.com", "retries": 0, "note": "",
            }],
        }

        state = _TuiState()
        state.inspector_open = True
        state.inspector_tab = "progress"
        out_prog = _render_tui_text(mgr, state)
        self.assertNotIn("No segment metadata on disk yet", out_prog)
        self.assertIn("Progress", out_prog)
        self.assertIn("Conns 1/4", out_prog)
        self.assertIn("strm", out_prog)
        self.assertIn("/?", out_prog)

        state.inspector_tab = "conns"
        out_conns = _render_tui_text(mgr, state)
        self.assertIn("downloading", out_conns)
        self.assertIn("Content-Length", out_conns)

        state.inspector_tab = "overview"
        out_ov = _render_tui_text(mgr, state)
        self.assertIn("1/4 conns", out_ov)

        # Verify failed job shows plain-language diagnosis in Overview
        j_fail = Job(
            url="https://cdn.example.com/signed.bin",
            filename="signed.bin",
            dest=os.path.join(self.tmp, "signed.bin"),
            status=Status.FAILED,
            error="HTTP 403",
        )
        mgr.store.upsert_job(j_fail)
        state.selected_idx = 0  # newest first -> j_fail
        out_fail = _render_tui_text(mgr, state)
        self.assertIn("Link Expired", out_fail)
        self.assertIn("Denied", out_fail)

    def test_telemetry_from_disk_handles_missing_and_completed(self):
        t_done = telemetry_from_disk(None, total=5000, downloaded=5000, status="completed", max_connections=4)
        self.assertEqual(t_done["downloaded"], 5000)
        self.assertEqual(len(t_done["spans"]), 1)
        t_stream = telemetry_from_disk(None, total=0, downloaded=2048, status="paused", max_connections=4)
        self.assertEqual(t_stream["mode"], "stream_unknown")
        self.assertEqual(t_stream["spans"][0][1], 2048)

    def test_loopback_auto_auth_and_security_boundaries(self):
        import urllib.error
        mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "autoauth.db"), auto_categorize=False)
        self.addCleanup(mgr.store.close)
        token = "tok-auto-secret"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, token))
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{port}"

        # 1. Raw API without visiting dashboard is still 401
        with self.assertRaises(urllib.error.HTTPError) as e_unauth:
            urllib.request.urlopen(f"{base}/api/snapshot", timeout=5)
        self.assertEqual(e_unauth.exception.code, 401)

        # 2. Direct browser GET / on loopback auto-mints HttpOnly; SameSite=Strict session cookie
        with urllib.request.urlopen(f"{base}/", timeout=5) as r:
            self.assertEqual(r.status, 200)
            sc = r.headers.get("Set-Cookie") or ""
            self.assertIn("opendl_session=", sc)
            self.assertIn("HttpOnly", sc)
            self.assertIn("SameSite=Strict", sc)
            cookie_pair = sc.split(";", 1)[0]

        # Subsequent /api/snapshot with that cookie works immediately without ever entering a token
        req_snap = urllib.request.Request(f"{base}/api/snapshot", headers={"Cookie": cookie_pair})
        with urllib.request.urlopen(req_snap, timeout=5) as r_snap:
            self.assertEqual(r_snap.status, 200)
            self.assertTrue(json.loads(r_snap.read().decode())["ok"])

        # 3. DNS rebinding Host header is NOT granted an auto-session cookie
        req_rebind = urllib.request.Request(f"{base}/", headers={"Host": f"evil.example:{port}"})
        with urllib.request.urlopen(req_rebind, timeout=5) as r_reb:
            self.assertNotIn("opendl_session=", r_reb.headers.get("Set-Cookie") or "")

        # 4. Cross-site fetch (non-navigation) is NOT granted an auto-session cookie
        req_xsite = urllib.request.Request(
            f"{base}/",
            headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
        )
        with urllib.request.urlopen(req_xsite, timeout=5) as r_xs:
            self.assertNotIn("opendl_session=", r_xs.headers.get("Set-Cookie") or "")

        # 5. Explicit Sign Out sets opendl_logged_out=1 so revisiting / stays signed out until explicit login
        req_out = urllib.request.Request(
            f"{base}/api/auth/logout",
            data=b"{}",
            headers={"Cookie": cookie_pair, "X-OpenDL-CSRF": "1", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_out, timeout=5) as r_out:
            self.assertEqual(r_out.status, 200)
            all_sc = r_out.headers.get_all("Set-Cookie") or []
            self.assertTrue(any("opendl_logged_out=1" in h for h in all_sc))

        req_after_out = urllib.request.Request(f"{base}/", headers={"Cookie": "opendl_logged_out=1"})
        with urllib.request.urlopen(req_after_out, timeout=5) as r_ao:
            self.assertNotIn("opendl_session=", r_ao.headers.get("Set-Cookie") or "")

        # 6. Remote daemon (allow_remote=True) never auto-mints a session cookie on GET /
        srv_rem = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, token, allow_remote=True))
        threading.Thread(target=srv_rem.serve_forever, daemon=True).start()
        self.addCleanup(srv_rem.server_close)
        self.addCleanup(srv_rem.shutdown)
        with urllib.request.urlopen(f"http://127.0.0.1:{srv_rem.server_address[1]}/", timeout=5) as r_rem:
            self.assertNotIn("opendl_session=", r_rem.headers.get("Set-Cookie") or "")


if __name__ == "__main__":
    unittest.main()
