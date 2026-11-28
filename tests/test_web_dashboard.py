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
                self.assertIn("qsTok || localStorage.getItem('opendl_token')", html)
                self.assertIn("concVal", html)
                self.assertNotIn('onclick="op(', html)
        self.assertIn("--spring-pop:", DASHBOARD_HTML)
        self.assertIn("Sea Glass Light", DASHBOARD_HTML)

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
        mcp = build_mcp(self.mgr, allow_private=True)
        tools = {t.name: t for t in mcp._tool_manager.list_tools()} if hasattr(mcp, "_tool_manager") else {}
        if "opendl_add" in tools:
            out = tools["opendl_add"].fn(url="https://example.com/model.gguf")
            self.assertTrue(out["ok"])
            j = self.mgr.get(out["id"])
            self.assertEqual(j.meta.get("origin"), "mcp")
            self.assertEqual(j.meta.get("actor"), "opendl-mcp")


if __name__ == "__main__":
    unittest.main()
