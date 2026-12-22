"""Tests for Sea Glass Web Dashboard HTML, daemon segment/queue APIs, and MCP origin tagging."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from opendl.core import DownloadManager
from opendl.core.model import Job, Queue, Status
from opendl.core.net import urlopen_safe
from opendl.mcp.server import build_mcp, mcp_available
from opendl.web.daemon import _job_with_segments, _make_handler
from opendl.web.dashboard import DASHBOARD_HTML


class TestWebDashboardAndDaemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-web-")
        self.dl = os.path.join(self.tmp, "dl")
        os.makedirs(self.dl, exist_ok=True)
        self.mgr = DownloadManager(download_dir=self.dl, db_path=os.path.join(self.tmp, "opendl.db"))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.mgr, "tok-secret"))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.mgr.stop()
        self.mgr.store.close()

    def _call(self, path: str, body: dict | None = None):
        raw = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=raw,
            headers={"Authorization": "Bearer tok-secret", "Content-Type": "application/json"},
            method="POST" if body is not None else "GET",
        )
        with urlopen_safe(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def test_dashboard_html_routes_and_security_invariants(self):
        for route in ("/", "/dashboard"):
            with urlopen_safe(f"{self.base}{route}", timeout=5) as r:
                self.assertEqual(r.status, 200)
                html = r.read().decode("utf-8")
                self.assertIn("OpenDL", html)
                self.assertIn("esc(", html)
                self.assertNotIn("localStorage.getItem('opendl_token')", html)
                self.assertIn("/api/auth/login", html)
                self.assertIn("concVal", html)
                self.assertNotIn('onclick="op(', html)
                csp = r.headers.get("Content-Security-Policy", "")
                self.assertIn("script-src 'nonce-", csp)
                self.assertIn('nonce="', html)
        self.assertIn("--spring-pop:", DASHBOARD_HTML)
        self.assertIn("Sea Glass Light", DASHBOARD_HTML)
        self.assertNotIn("__OPENDL_DASHBOARD_", DASHBOARD_HTML)

    def test_job_segments_endpoint_reads_part_progress(self):
        dest = os.path.join(self.dl, "big.bin")
        parts = dest + ".opendl-parts"
        os.makedirs(parts, exist_ok=True)
        with open(dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({"url": "http://example.invalid/big.bin", "total": 2000, "segments": [[0, 999], [1000, 1999]]}, f)
        with open(os.path.join(parts, "seg_000000"), "wb") as f:
            f.write(b"a" * 500)
        with open(os.path.join(parts, "seg_000001"), "wb") as f:
            f.write(b"b" * 250)

        job = Job(url="http://example.invalid/big.bin", filename="big.bin", dest=dest,
                  status=Status.PAUSED, total=2000, downloaded=750, connections=2)
        self.mgr.store.upsert_job(job)

        enriched = _job_with_segments(job)
        self.assertEqual(enriched["segments"], [50.0, 25.0])

        st, res = self._call(f"/api/jobs/{job.id}")
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["segments"], [50.0, 25.0])

    def test_queue_scoped_pause_resume_cancel_all(self):
        self.mgr.add_queue(Queue(name="alpha", concurrency=2))
        self.mgr.add_queue(Queue(name="beta", concurrency=2))
        j1 = Job(url="http://example.invalid/a.bin", filename="a.bin", queue="alpha", status=Status.QUEUED)
        j2 = Job(url="http://example.invalid/b.bin", filename="b.bin", queue="beta", status=Status.QUEUED)
        self.mgr.store.upsert_job(j1)
        self.mgr.store.upsert_job(j2)

        _, res = self._call("/api/pause_all", {"queue": "alpha"})
        self.assertEqual(res["count"], 1)
        self.assertEqual(self.mgr.get(j1.id).status, Status.PAUSED)
        self.assertEqual(self.mgr.get(j2.id).status, Status.QUEUED)

        _, res = self._call("/api/resume_all", {"queue": "alpha"})
        self.assertEqual(res["count"], 1)
        self.assertEqual(self.mgr.get(j1.id).status, Status.QUEUED)

        _, res = self._call("/api/cancel_all", {"queue": "beta"})
        self.assertEqual(res["count"], 1)
        self.assertEqual(self.mgr.get(j2.id).status, Status.CANCELED)
        self.assertEqual(self.mgr.get(j1.id).status, Status.QUEUED)

    @unittest.skipUnless(mcp_available(), "fastmcp not installed")
    def test_mcp_add_tags_origin_metadata(self):
        mcp = build_mcp(self.mgr, allow_private=True, min_free_disk_bytes=0)
        tools = {t.name: t for t in mcp._tool_manager.list_tools()} if hasattr(mcp, "_tool_manager") else {}
        if "opendl_add" in tools:
            out = tools["opendl_add"].fn(url="https://example.com/model.gguf")
            self.assertTrue(out["ok"])
            j = self.mgr.get(out["id"])
            self.assertEqual(j.meta.get("origin"), "mcp")
            self.assertEqual(j.meta.get("actor"), "opendl-mcp")


    def test_token_rotate_and_referrer_policy(self):
        with urlopen_safe(f"{self.base}/", timeout=5) as r:
            self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        st, res = self._call("/api/token_rotate", {})
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        new_tok = res["token"]
        self.assertTrue(len(new_tok) >= 32)
        self.assertNotEqual(new_tok, "tok-secret")
        # Old token must now be rejected
        req_old = urllib.request.Request(
            f"{self.base}/api/version",
            headers={"Authorization": "Bearer tok-secret"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urlopen_safe(req_old, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        # New token must succeed
        req_new = urllib.request.Request(
            f"{self.base}/api/version",
            headers={"Authorization": f"Bearer {new_tok}"},
        )
        with urlopen_safe(req_new, timeout=5) as r2:
            self.assertEqual(r2.status, 200)

    def test_safety_blocks_non_http_torrent_scheme(self):
        from opendl.mcp.safety import UnsafeUrl, validate_url
        with self.assertRaises(UnsafeUrl):
            validate_url("gopher://example.com/evil.torrent", allow_torrent=True, allow_private=True)
        with self.assertRaises(UnsafeUrl):
            validate_url("ftp://example.com/evil.torrent", allow_torrent=True, allow_private=True)
        self.assertTrue(validate_url("magnet:?xt=urn:btih:1234", allow_torrent=True).startswith("magnet:"))

    def test_favicon_snapshot_nullable_add_config_and_dashboard_optimizations(self):
        # Unauthenticated /favicon.ico returns 200 SVG
        with urlopen_safe(f"{self.base}/favicon.ico", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("image/svg+xml", r.headers.get("Content-Type", ""))
            self.assertIn(b"<svg", r.read())

        # /api/add accepts nullable JSON fields cleanly
        st, add_res = self._call("/api/add", {
            "urls": ["http://example.invalid/null-fields.bin"],
            "connections": None,
            "priority": None,
            "speed_limit": None,
            "retries": None,
            "on_duplicate": "smart",
        })
        self.assertEqual(st, 200)
        self.assertTrue(add_res["ok"])
        jid = add_res["data"][0]["id"]

        # Duplicate add returns duplicate=True with smart policy
        st2, dup_res = self._call("/api/add", {
            "urls": ["http://example.invalid/null-fields.bin"],
            "on_duplicate": "policy",
        })
        self.assertEqual(st2, 200)
        self.assertTrue(dup_res["data"][0]["duplicate"])

        # Single-request /api/snapshot returns stats, jobs, selected job, and config
        st_s, snap = self._call(f"/api/snapshot?job_id={jid}")
        self.assertEqual(st_s, 200)
        self.assertEqual(snap["data"]["selected"]["id"], jid)
        self.assertEqual(snap["data"]["config"]["duplicate_policy"], "smart")
        self.assertEqual(snap["data"]["config"]["proxy_mode"], "system")

        # Update proxy_mode and duplicate_policy via /api/config
        st_c, cfg_res = self._call("/api/config", {
            "proxy_mode": "direct",
            "proxy_url": "",
            "duplicate_policy": "resume",
        })
        self.assertEqual(st_c, 200)
        self.assertEqual(cfg_res["data"]["proxy_mode"], "direct")
        self.assertEqual(cfg_res["data"]["duplicate_policy"], "resume")

        # Verify Web UI performance & fullscreen optimizations are present
        self.assertNotIn("fonts.googleapis.com", DASHBOARD_HTML)
        self.assertNotIn("feTurbulence", DASHBOARD_HTML)
        self.assertNotIn("backdrop-filter:blur", DASHBOARD_HTML)
        self.assertIn("fullscreenBtn", DASHBOARD_HTML)
        self.assertIn("/api/snapshot", DASHBOARD_HTML)
        self.assertIn("api('/api/token_rotate', {})", DASHBOARD_HTML)
        self.assertIn("proxyModeSel", DASHBOARD_HTML)
        self.assertIn("dupPolicySel", DASHBOARD_HTML)
        self.assertIn("optOnDup", DASHBOARD_HTML)
        self.assertIn("x.queue||''", DASHBOARD_HTML)
        self.assertIn("@media (max-width:1360px)", DASHBOARD_HTML)
        self.assertIn("st-missing", DASHBOARD_HTML)
        self.assertIn("file_missing", DASHBOARD_HTML)

    def test_snapshot_exposes_missing_file_on_disk(self):
        fpath = os.path.join(self.dl, "vanished.bin")
        with open(fpath, "wb") as fp:
            fp.write(b"hello-world")
        j = self.mgr.add("http://example.invalid/vanished.bin")
        j.dest = fpath
        j.status = Status.COMPLETED
        j.total = 11
        j.downloaded = 11
        self.mgr.store.upsert_job(j)

        st1, snap1 = self._call(f"/api/snapshot?job_id={j.id}")
        self.assertEqual(st1, 200)
        self.assertFalse(snap1["data"]["selected"]["file_missing"])
        self.assertEqual(snap1["data"]["stats"]["missing"], 0)

        # Delete the completed file externally
        os.remove(fpath)
        st2, snap2 = self._call(f"/api/snapshot?job_id={j.id}")
        self.assertEqual(st2, 200)
        self.assertTrue(snap2["data"]["selected"]["file_missing"])
        self.assertEqual(snap2["data"]["stats"]["missing"], 1)

    def test_priority_and_prioritize_now_endpoints(self):
        j = self.mgr.add("http://example.invalid/prio-web.bin")
        self.mgr.pause(j.id)
        st1, r1 = self._call("/api/priority", {"id": j.id, "priority": "high"})
        self.assertEqual(st1, 200)
        self.assertTrue(r1["ok"])
        self.assertEqual(self.mgr.get(j.id).priority, 1)
        self.assertEqual(self.mgr.get(j.id).priority_label, "High")

        st2, r2 = self._call("/api/priority", {"id": j.id, "priority": "low"})
        self.assertEqual(st2, 200)
        self.assertEqual(self.mgr.get(j.id).priority, -1)

        st3, r3 = self._call("/api/prioritize_now", {"id": j.id})
        self.assertEqual(st3, 200)
        self.assertTrue(r3["ok"])
        self.assertGreaterEqual(self.mgr.get(j.id).priority, 1)
        self.assertEqual(self.mgr.get(j.id).status, Status.QUEUED)
        self.assertIn("drPrioNowBtn", DASHBOARD_HTML)
        self.assertIn("/api/prioritize_now", DASHBOARD_HTML)

    def test_modern_ergonomic_web_ui_features(self):
        # Context-aware toolbar & overflow menu
        for token in (
            "moreMenuBtn",
            "moreMenu",
            "retryFailedBtn",
            "purgeDoneBtn",
            "cancelAllBtn",
        ):
            self.assertIn(token, DASHBOARD_HTML)

        # Persistent FDM-style bottom status bar
        for token in (
            "statusBar",
            "sparkLine",
            "peakLbl",
            "sessLbl",
            "missingAlertBtn",
            "seqModeBtn",
            "globalCapSel",
            "snailModeBtn",
        ):
            self.assertIn(token, DASHBOARD_HTML)

        # Power-user Downloads table: multi-select, bulk bar, sorting, context menu
        for token in (
            "chkAll",
            "bulkBar",
            "bulkQueueSel",
            'data-bulk="prio_high"',
            'data-bulk="delete"',
            'data-sort="priority"',
            "sortJobs",
            "ctxMenu",
            "openCtxMenu",
        ):
            self.assertIn(token, DASHBOARD_HTML)

        # Zero-friction input (global Ctrl+V paste + Full-Viewport Sea Glass Drag & Drop + New Download modal)
        for token in (
            "dropOverlay",
            "drop-border-svg",
            "Drag-and-drop URL or torrent file",
            "addBrowseBtn",
            "addDupBanner",
            "/api/stage_torrent",
            "extractUrlsFromText",
            "addEventListener('paste'",
        ):
            self.assertIn(token, DASHBOARD_HTML)

        # Auto-save Smart Inspector with Overview / Job Events tabs + speed presets
        for token in (
            "drTabs",
            "drPrioGroup",
            "drEventsPane",
            "data-drcap",
            "sbQueueFilterGroup",
            "sbQueueFilterList",
        ):
            self.assertIn(token, DASHBOARD_HTML)

    def test_stage_torrent_endpoint_validates_and_saves_file(self):
        import base64
        import urllib.error

        # Valid bencoded torrent dictionary
        sample = b"d8:announce20:http://tracker.local4:infod4:name10:sample.isoee"
        st, res = self._call(
            "/api/stage_torrent",
            {"filename": "ubuntu-24.04.torrent", "data_b64": base64.b64encode(sample).decode("ascii")},
        )
        self.assertEqual(st, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(os.path.isfile(res["path"]))
        self.assertEqual(open(res["path"], "rb").read(), sample)
        self.assertEqual(res["filename"], "ubuntu-24.04.torrent")

        # Non-bencode payload rejected with 400
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._call(
                "/api/stage_torrent",
                {"filename": "evil.torrent", "data_b64": base64.b64encode(b"not-a-torrent").decode("ascii")},
            )
        self.assertEqual(ctx.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
