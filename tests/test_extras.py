"""Tests for opendl.extras features."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from opendl.core.errors import DownloadError
from opendl.engine.http import HttpEngine
from opendl.extras import (
    CATEGORY_RULES, DEFAULT_PROFILES, DomainRateLimiter, Metrics, RssScheduler, WatchFolder,
    category_rule, connect_info, download_with_mirrors, extract_archive, find_checksum,
    find_companion_manifests, fetch_manifest, get_profile, notify, notify_webhook, parse_feed,
    parse_manifest, post_process, service_plan, sort_mirrors_fastest, verify_with_manifest,
)

from tests.rangeserver import start_server


def _mkfile(path, data=b"hello"):
    with open(path, "wb") as f:
        f.write(data)
    return path


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-extra-"); self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class TestMirrors(Temp):
    def test_download_with_mirrors_failover(self):
        www1 = os.path.join(self.tmp, "w1"); os.makedirs(www1)
        www2 = os.path.join(self.tmp, "w2"); os.makedirs(www2)
        data = os.urandom(50000)
        _mkfile(os.path.join(www2, "f.bin"), data)
        sha = hashlib.sha256(data).hexdigest()
        # w1 has no file (404); w2 has it
        httpd1, p1 = start_server(www1); self.addCleanup(httpd1.server_close); self.addCleanup(httpd1.shutdown)
        httpd2, p2 = start_server(www2); self.addCleanup(httpd2.server_close); self.addCleanup(httpd2.shutdown)
        dest = os.path.join(self.tmp, "out", "f.bin"); os.makedirs(os.path.dirname(dest))
        eng = HttpEngine()
        out = download_with_mirrors(eng, [f"http://127.0.0.1:{p1}/f.bin", f"http://127.0.0.1:{p2}/f.bin"], dest, connections=2)
        self.assertTrue(os.path.exists(out)); self.assertEqual(os.path.getsize(out), len(data))
        with open(out, "rb") as _f:
            self.assertEqual(hashlib.sha256(_f.read()).hexdigest(), sha)

    def test_all_mirrors_fail(self):
        www = os.path.join(self.tmp, "empty"); os.makedirs(www)
        httpd, p = start_server(www); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        with self.assertRaises((DownloadError, RuntimeError)):
            download_with_mirrors(HttpEngine(), [f"http://127.0.0.1:{p}/nope1", f"http://127.0.0.1:{p}/nope2"],
                                  os.path.join(self.tmp, "x.bin"), connections=1, retries=1)

    def test_sort_mirrors_fastest(self):
        www = os.path.join(self.tmp, "w"); os.makedirs(www); _mkfile(os.path.join(www, "f"), b"x")
        httpd, p = start_server(www); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        urls = [f"http://127.0.0.1:{p}/f", "http://127.0.0.1:1/dead"]
        ordered = sort_mirrors_fastest(urls, timeout=1.0)
        self.assertEqual(ordered[0], urls[0]); self.assertEqual(ordered[-1], urls[1])


class TestChecksumManifest(Temp):
    def test_parse_and_find(self):
        h = "a" * 64
        txt = f"{h}  myfile.bin\n{'b'*64} *other.bin\n# comment\nname2 = {'c'*64}\n"
        m = parse_manifest(txt)
        self.assertEqual(m["myfile.bin"], h); self.assertEqual(m["other.bin"], "b" * 64); self.assertEqual(m["name2"], "c" * 64)
        self.assertEqual(find_checksum("/x/myfile.bin", txt), h); self.assertIsNone(find_checksum("nope", txt))

    def test_verify_with_manifest(self):
        data = b"opendl-test-data"
        p = _mkfile(os.path.join(self.tmp, "file.bin"), data)
        sha = hashlib.sha256(data).hexdigest()
        self.assertTrue(verify_with_manifest(p, f"{sha}  file.bin"))
        self.assertFalse(verify_with_manifest(p, f"{'0'*64}  file.bin"))
        self.assertFalse(verify_with_manifest(p, "nothing here"))

    def test_fetch_manifest_and_companion(self):
        www = os.path.join(self.tmp, "w"); os.makedirs(www)
        data = b"zzz"; _mkfile(os.path.join(www, "f.bin"), data)
        sha = hashlib.sha256(data).hexdigest()
        _mkfile(os.path.join(www, "f.bin.sha256"), f"{sha}  f.bin".encode())
        _mkfile(os.path.join(www, "SHA256SUMS"), f"{sha}  f.bin".encode())
        httpd, port = start_server(www); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        text = fetch_manifest(f"http://127.0.0.1:{port}/f.bin.sha256")
        self.assertIn(sha, text)
        self.assertTrue(verify_with_manifest(os.path.join(www, "f.bin"), text))
        companions = find_companion_manifests(os.path.join(www, "f.bin"))
        self.assertTrue(any(c.endswith("f.bin.sha256") for c in companions))
        self.assertTrue(any(c.endswith("SHA256SUMS") for c in companions))


class TestArchivePostproc(Temp):
    def test_extract_zip_and_tar_safe(self):
        # zip
        zsrc = os.path.join(self.tmp, "a.txt"); _mkfile(zsrc, b"hello")
        zp = os.path.join(self.tmp, "a.zip")
        with zipfile.ZipFile(zp, "w") as z: z.write(zsrc, "a.txt")
        out = extract_archive(zp, os.path.join(self.tmp, "zout"))
        self.assertTrue(os.path.exists(os.path.join(out, "a.txt")))
        # tar.gz
        tp = os.path.join(self.tmp, "a.tar.gz")
        with tarfile.open(tp, "w:gz") as t: t.add(zsrc, "a.txt")
        out2 = extract_archive(tp, os.path.join(self.tmp, "tout"))
        self.assertTrue(os.path.exists(os.path.join(out2, "a.txt")))

    def test_extract_blocks_traversal(self):
        zp = os.path.join(self.tmp, "evil.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("../evil.txt", "x")
        with self.assertRaises(ValueError):
            extract_archive(zp, os.path.join(self.tmp, "z"))

    def test_post_process_move_rename_extract(self):
        # zip containing a file
        zsrc = os.path.join(self.tmp, "inner.txt"); _mkfile(zsrc, b"hi")
        zp = os.path.join(self.tmp, "pack.zip")
        with zipfile.ZipFile(zp, "w") as z: z.write(zsrc, "inner.txt")
        moved = os.path.join(self.tmp, "moved"); os.makedirs(moved)
        out = post_process(zp, extract=True, move_to=moved, rename_to="renamed.zip")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "inner.txt")))  # extracted next to zip
        self.assertTrue(out.startswith(moved + os.sep)); self.assertTrue(out.endswith("renamed.zip")); self.assertTrue(os.path.exists(out))


class TestNotify(Temp):
    def test_notify_webhook_unreachable(self):
        self.assertFalse(notify_webhook("http://127.0.0.1:1/x", {"a": 1}, timeout=1))

    def test_notify_webhook_success(self):
        captured = {}
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0)); captured["body"] = self.rfile.read(n).decode()
                self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), H); port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start(); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        self.assertTrue(notify_webhook(f"http://127.0.0.1:{port}/hook", {"event": "x", "message": "hi"}))
        self.assertEqual(json.loads(captured["body"])["message"], "hi")
        r = notify("job.completed", "done", webhook=f"http://127.0.0.1:{port}/hook")
        self.assertTrue(r["webhook"])


class TestMetrics(unittest.TestCase):
    def test_metrics(self):
        m = Metrics(); m.inc("downloads"); m.inc("downloads", 2); m.set("active", 3)
        prom = m.render_prometheus(); self.assertIn("opendl_downloads 3", prom); self.assertIn("opendl_active 3", prom)
        snap = m.snapshot(); self.assertEqual(snap["counters"]["downloads"], 3); self.assertEqual(snap["gauges"]["active"], 3)


class TestWatchFolder(Temp):
    def test_watch_once_and_thread(self):
        got = []
        wf = WatchFolder(self.tmp, on_new=got.append, interval=0.05)
        _mkfile(os.path.join(self.tmp, "ignore.part"), b"0")
        _mkfile(os.path.join(self.tmp, "a.txt"), b"1")
        new = wf.scan_once(); self.assertEqual(len(new), 1)
        self.assertTrue(new[0].endswith("a.txt"))
        self.assertEqual(wf.scan_once(), [])  # already seen
        _mkfile(os.path.join(self.tmp, "b.txt"), b"2")
        wf2 = WatchFolder(self.tmp, on_new=got.append, interval=0.05); wf2.start(); import time as _t; _t.sleep(0.25); wf2.stop()
        self.assertTrue(len(got) >= 2)


class TestRss(unittest.TestCase):
    RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
      <item><title>One</title><link>http://x/1</link><guid>1</guid><pubDate>Mon, 01 Jan 2026 00:00:00 GMT</pubDate></item>
      <item><title>Two</title><link>http://x/2</link><guid>2</guid></item></channel></rss>"""
    ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>
      <entry><title>A</title><link href="http://x/a"/><id>a1</id><updated>2026-01-01T00:00:00Z</updated></entry></feed>"""

    def test_parse_rss(self):
        items = parse_feed(self.RSS); self.assertEqual(len(items), 2); self.assertEqual(items[0]["title"], "One"); self.assertEqual(items[0]["id"], "1")

    def test_parse_atom(self):
        items = parse_feed(self.ATOM); self.assertEqual(len(items), 1); self.assertEqual(items[0]["link"], "http://x/a"); self.assertEqual(items[0]["id"], "a1")

    def test_rss_scheduler_new_only(self):
        from unittest import mock
        first = parse_feed(self.RSS)
        second = first + [{"title": "Three", "link": "http://x/3", "id": "3", "published": ""}]
        sched = RssScheduler()
        with mock.patch("opendl.extras.fetch_feed", side_effect=[first, second]):
            n1 = sched.new_items("http://feed.example/rss")
            n2 = sched.new_items("http://feed.example/rss")
        self.assertEqual(len(n1), 2)
        self.assertEqual([x["id"] for x in n2], ["3"])


class TestProfiles(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(get_profile("fast")["connections"], 16); self.assertEqual(get_profile("nope")["connections"], 4)
        self.assertEqual(DEFAULT_PROFILES["video"]["backend"], "ytdlp"); self.assertEqual(get_profile("gentle")["speed_limit"], 500000)

    def test_category_rule(self):
        self.assertEqual(category_rule("Archive")["post"], ["extract=true"]); self.assertEqual(category_rule("Video")["dir"], "Video"); self.assertIn("Other", CATEGORY_RULES); self.assertEqual(category_rule("ZZZ")["dir"], "Other")


class TestServiceConnect(unittest.TestCase):
    def test_service_plan(self):
        s = service_plan(name="x", root="D", port=9000); self.assertIn("opendl-mcp", s["command"]); self.assertIn("systemd_user_unit", s); self.assertIn("windows_scheduled_task", s); self.assertIn("CHANGE_ME", s["systemd_user_unit"]); self.assertNotIn("secret", s["systemd_user_unit"].lower().split("change_me")[0])

    def test_connect_info(self):
        c = connect_info("127.0.0.1:1700", token="t"); self.assertEqual(c["base_url"], "http://127.0.0.1:1700"); self.assertTrue(c["mcp_url"].endswith("/mcp")); self.assertEqual(c["headers"]["Authorization"], "Bearer t")


class TestDomainRate(Temp):
    def test_per_domain(self):
        r = DomainRateLimiter(default=0); r.set("example.com", 10000); r.acquire("http://example.com/x", 5000); r.acquire("http://other.com/x", 5000)
        self.assertIn("example.com", r.limiters); self.assertIn("other.com", r.limiters); self.assertEqual(r.limiters["example.com"].rate, 10000); self.assertEqual(r.limiters["other.com"].rate, 0)


if __name__ == "__main__":
    unittest.main()
