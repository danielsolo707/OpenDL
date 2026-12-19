"""OpenDL test suite (stdlib unittest; runs on Colab and local)."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from opendl import __version__
from opendl.core.categorize import categorize
from opendl.core import DownloadManager, aria2c_available, ytdlp_available
from opendl.engine.http import HttpEngine, DownloadError, file_checksum
from opendl.core.model import Job, Queue, Schedule, Status
from opendl.core.probe import sanitize_filename, detect_protocol
from opendl.core.ratelimit import RateLimiter
from opendl.core.scheduler import should_fire
from opendl.core.store import Store
from opendl.tui import smoke

from tests.rangeserver import start_server


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def make_file(path, size):
    data = os.urandom(size)
    with open(path, "wb") as f:
        f.write(data)
    return data


class TempMixin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class TestModel(unittest.TestCase):
    def test_version(self):
        self.assertTrue(__version__)

    def test_sanitize_filename(self):
        self.assertEqual(sanitize_filename("a/b/c.txt"), "c.txt")
        self.assertEqual(sanitize_filename("..\\evil.txt"), "evil.txt")
        self.assertNotIn("..", sanitize_filename("../x"))
        self.assertEqual(sanitize_filename(""), "download")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertNotIn("/", sanitize_filename("a/b"))
        self.assertNotIn("\\", sanitize_filename("a\\b"))

    def test_detect_protocol(self):
        self.assertEqual(detect_protocol("http://x/y"), "http")
        self.assertEqual(detect_protocol("https://x/y"), "https")
        self.assertEqual(detect_protocol("magnet:?xt=urn:btih:abc"), "bittorrent")
        self.assertEqual(detect_protocol("http://x/f.torrent"), "bittorrent")
        self.assertEqual(detect_protocol("ftp://x/f"), "ftp")
        self.assertEqual(detect_protocol("http://x/f.metalink"), "metalink")

    def test_categorize(self):
        self.assertEqual(categorize("a.mp4"), "Video")
        self.assertEqual(categorize("a.mp3"), "Music")
        self.assertEqual(categorize("a.pdf"), "Document")
        self.assertEqual(categorize("a.zip"), "Archive")
        self.assertEqual(categorize("a.exe"), "Program")
        self.assertEqual(categorize("a.png"), "Image")
        self.assertEqual(categorize("a.unknownext"), "Other")

    def test_job_progress(self):
        j = Job(url="http://x", total=100, downloaded=50)
        self.assertEqual(j.progress, 50.0)
        j.status = Status.COMPLETED; j.total = 0
        self.assertEqual(j.progress, 100.0)


class TestRateLimit(unittest.TestCase):
    def test_unlimited(self):
        r = RateLimiter(0); t = time.time(); r.acquire(10**9); self.assertLess(time.time() - t, 0.5)

    def test_limited(self):
        r = RateLimiter(10000)  # 10k/s
        r.acquire(10000)  # drain bucket
        t = time.time(); r.acquire(5000); r.acquire(5000); elapsed = time.time() - t
        self.assertGreaterEqual(elapsed, 0.5)


class TestScheduler(unittest.TestCase):
    def test_interval(self):
        import datetime
        now = datetime.datetime(2026, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
        s = Schedule(kind="interval", interval_seconds=60)
        self.assertTrue(should_fire(s, now, 0))
        self.assertFalse(should_fire(s, now, now.timestamp()))
        self.assertTrue(should_fire(s, now, now.timestamp() - 61))

    def test_disabled(self):
        import datetime
        now = datetime.datetime(2026, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
        s = Schedule(kind="interval", interval_seconds=1, enabled=False)
        self.assertFalse(should_fire(s, now, 0))

    def test_window(self):
        import datetime
        from opendl.core.scheduler import in_window
        night = datetime.datetime(2026, 1, 1, 23, 30)
        day = datetime.datetime(2026, 1, 1, 10, 0)
        s = Schedule(start="22:00", stop="06:00")
        self.assertTrue(in_window(s, night)); self.assertFalse(in_window(s, day))

    def test_next_fire(self):
        import datetime
        from opendl.core.scheduler import next_fire
        utc = datetime.timezone.utc
        now = datetime.datetime(2026, 12, 6, 10, 0, tzinfo=utc)
        self.assertEqual(next_fire(Schedule(kind="daily", at="12:30"), now),
                         datetime.datetime(2026, 12, 6, 12, 30, tzinfo=utc))
        self.assertEqual(next_fire(Schedule(kind="daily", at="09:00"), now),
                         datetime.datetime(2026, 12, 7, 9, 0, tzinfo=utc))
        weekly = next_fire(Schedule(kind="weekly", at="08:00", days=[0]), now)
        self.assertIsNotNone(weekly)
        self.assertEqual(weekly.weekday(), 0)
        self.assertEqual((weekly.hour, weekly.minute), (8, 0))
        self.assertGreater(weekly, now)
        self.assertLessEqual(weekly, now + datetime.timedelta(days=8))
        self.assertEqual(
            next_fire(Schedule(kind="interval", interval_seconds=3600, last_fired=now.timestamp() - 1200), now),
            datetime.datetime.fromtimestamp(now.timestamp() + 2400, utc),
        )
        self.assertIsNone(next_fire(Schedule(kind="daily", at="01:00", enabled=False), now))


class TestStore(TempMixin):
    def test_roundtrip_and_recover(self):
        st = Store(os.path.join(self.tmp, "t.db"))
        j = Job(url="http://x/f", filename="f", dest="d", total=10, downloaded=3, status=Status.ACTIVE)
        st.upsert_job(j)
        got = st.get_job(j.id)
        self.assertEqual(got.url, "http://x/f"); self.assertEqual(got.downloaded, 3); self.assertEqual(got.status, Status.ACTIVE)
        n = st.recover_unfinished(); self.assertEqual(n, 1)
        self.assertEqual(st.get_job(j.id).status, Status.QUEUED)
        st.upsert_queue(Queue(name="q", concurrency=7)); self.assertEqual(st.list_queues()[0].concurrency, 7)
        st.upsert_schedule(Schedule(target="q", kind="interval", interval_seconds=5))
        self.assertEqual(len(st.list_schedules()), 1)
        st.close()


class _ServerMixin(TempMixin):
    def setUp(self):
        super().setUp()
        self.www = os.path.join(self.tmp, "www"); os.makedirs(self.www)
        self.httpd, self.port = start_server(self.www)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def url(self, name):
        return f"http://127.0.0.1:{self.port}/{name}"


class TestHttpEngine(_ServerMixin):
    SIZE = 1_000_003  # odd size

    def _src(self):
        p = os.path.join(self.www, "test.bin")
        self.data = make_file(p, self.SIZE)
        self.sha = sha256(p)
        return p

    def test_single_connection(self):
        self._src()
        dest = os.path.join(self.tmp, "out", "test.bin")
        eng = HttpEngine()
        eng.download(self.url("test.bin"), dest, connections=1)
        self.assertTrue(os.path.exists(dest)); self.assertEqual(os.path.getsize(dest), self.SIZE); self.assertEqual(sha256(dest), self.sha)

    def test_multi_connection(self):
        self._src()
        dest = os.path.join(self.tmp, "out", "test.bin")
        HttpEngine().download(self.url("test.bin"), dest, connections=8)
        self.assertEqual(os.path.getsize(dest), self.SIZE); self.assertEqual(sha256(dest), self.sha)

    def test_resume_single(self):
        self._src()
        dest = os.path.join(self.tmp, "out", "test.bin"); os.makedirs(os.path.dirname(dest))
        part = dest + ".part"
        with open(part, "wb") as f:
            f.write(self.data[:100000])  # simulate partial
        HttpEngine().download(self.url("test.bin"), dest, connections=1, retries=2)
        self.assertEqual(os.path.getsize(dest), self.SIZE); self.assertEqual(sha256(dest), self.sha)

    def test_checksum_ok_and_bad(self):
        self._src()
        dest = os.path.join(self.tmp, "out", "test.bin")
        HttpEngine().download(self.url("test.bin"), dest, connections=4, checksum=self.sha, checksum_type="sha256")
        self.assertEqual(sha256(dest), self.sha)
        with self.assertRaises(DownloadError):
            HttpEngine().download(self.url("test.bin"), os.path.join(self.tmp, "out", "x.bin"),
                                  connections=4, checksum="0" * 64, checksum_type="sha256")

    def test_speed_limit(self):
        self._src()
        dest = os.path.join(self.tmp, "out", "test.bin")
        t = time.time()
        HttpEngine().download(self.url("test.bin"), dest, connections=1, speed_limit=200000)  # 200k/s
        elapsed = time.time() - t
        self.assertEqual(sha256(dest), self.sha)
        self.assertGreaterEqual(elapsed, self.SIZE / 200000 - 1.0)

    def test_no_such_file(self):
        with self.assertRaises(DownloadError):
            HttpEngine().download(self.url("nope.bin"), os.path.join(self.tmp, "x.bin"), connections=1, retries=1)

    def test_file_checksum_types(self):
        p = os.path.join(self.tmp, "c")
        with open(p, "wb") as _f: _f.write(b"hello")
        self.assertEqual(file_checksum(p, "md5"), hashlib.md5(b"hello").hexdigest())
        self.assertEqual(file_checksum(p, "sha1"), hashlib.sha1(b"hello").hexdigest())
        self.assertEqual(file_checksum(p, "sha256"), hashlib.sha256(b"hello").hexdigest())


class TestManager(_ServerMixin):
    def _mgr(self, **kw):
        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl, exist_ok=True)
        m = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "t.db"), **kw)
        self.addCleanup(m.store.close)
        return m

    def test_default_auto_categorize_is_off(self):
        m = self._mgr()
        self.assertFalse(m.auto_categorize)

    def test_queue_and_wait_and_categorize(self):
        p = os.path.join(self.www, "movie.mp4"); make_file(p, 200000); src_sha = sha256(p)
        m = self._mgr(max_concurrent=2, auto_categorize=True)
        jobs = m.add_batch([self.url("movie.mp4")])
        m.start(); ok = m.wait(timeout=30); m.stop()
        self.assertTrue(ok)
        job = m.get(jobs[0].id)
        self.assertEqual(job.status, Status.COMPLETED)
        self.assertEqual(job.category, "Video")
        self.assertTrue(job.dest.replace("\\", "/").endswith("Video/movie.mp4"), job.dest)
        self.assertEqual(sha256(job.dest), src_sha)
        self.assertGreaterEqual(m.stats()["completed"], 1)

    def test_persistence_restart(self):
        p = os.path.join(self.www, "a.bin"); make_file(p, 50000); s = sha256(p)
        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl)
        db = os.path.join(dl, "t.db")
        m1 = DownloadManager(download_dir=dl, db_path=db); j = m1.add(self.url("a.bin")); jid = j.id; m1.store.close()
        m2 = DownloadManager(download_dir=dl, db_path=db)
        self.assertIsNotNone(m2.get(jid)); m2.start(); m2.wait([jid], timeout=30); m2.stop()
        self.assertEqual(m2.get(jid).status, Status.COMPLETED); self.assertEqual(sha256(m2.get(jid).dest), s)

    def test_fetch(self):
        p = os.path.join(self.www, "f.bin"); make_file(p, 12345); s = sha256(p)
        m = self._mgr()
        dest = m.fetch(self.url("f.bin"))
        self.assertTrue(os.path.exists(dest)); self.assertEqual(sha256(dest), s)

    def test_cancel_and_remove(self):
        m = self._mgr(); j = m.add(self.url("x.bin")); self.assertTrue(m.cancel(j.id)); self.assertEqual(m.get(j.id).status, Status.CANCELED)
        self.assertTrue(m.remove(j.id)); self.assertIsNone(m.get(j.id))

    def test_pause_resume_flag(self):
        m = self._mgr(); j = m.add(self.url("x.bin"))
        self.assertTrue(m.pause(j.id)); self.assertEqual(m.get(j.id).status, Status.PAUSED)
        self.assertTrue(m.resume(j.id)); self.assertIn(m.get(j.id).status, (Status.QUEUED, Status.ACTIVE))

    def test_set_limit_and_refresh(self):
        m = self._mgr(); j = m.add(self.url("x.bin"))
        self.assertTrue(m.set_limit(j.id, 1234)); self.assertEqual(m.get(j.id).speed_limit, 1234)
        self.assertTrue(m.refresh(j.id, self.url("y.bin"))); self.assertEqual(m.get(j.id).url, self.url("y.bin"))

    def test_queue_concurrency(self):
        m = self._mgr(); m.add_queue(Queue(name="q", concurrency=1)); self.assertEqual(m.list_queues()[0].name in ("default", "q"), True)

    def test_local_file(self):
        p = os.path.join(self.tmp, "local.txt")
        with open(p, "w") as _f: _f.write("hi")
        m = self._mgr(); j = m.add(p); self.assertEqual(j.status, Status.COMPLETED); self.assertTrue(os.path.exists(j.dest))


class TestDaemon(_ServerMixin):
    def test_api_token_and_flow(self):
        from opendl.web.daemon import _make_handler
        from http.server import ThreadingHTTPServer
        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl)
        m = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "t.db")); m.start()
        p = os.path.join(self.www, "z.bin"); make_file(p, 1000); s = sha256(p)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(m, "secret-token"))
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
        self.addCleanup(m.stop); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        from opendl.core.net import urlopen_safe
        base = f"http://127.0.0.1:{port}"
        # unauthorized
        with self.assertRaises(urllib.error.HTTPError):
            urlopen_safe(base + "/api/ls").read()
        def req(path, data=None, token="secret-token"):
            r = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                       headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
            return json.loads(urlopen_safe(r, timeout=10).read())
        self.assertTrue(req("/api/version")["ok"])
        add = req("/api/add", {"url": self.url("z.bin")})
        jid = add["data"][0]["id"]
        m.wait([jid], timeout=30)
        lst = req("/api/ls")["data"]
        self.assertTrue(any(j["id"] == jid and j["status"] == "completed" for j in lst))
        dest = [j for j in lst if j["id"] == jid][0]["dest"]
        self.assertEqual(sha256(dest), s)
        self.assertTrue(req("/api/status")["ok"])


class TestTui(_ServerMixin):
    def test_handle_key(self):
        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl)
        from opendl.tui import handle_key
        m = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "t.db"))
        j = m.add("http://127.0.0.1/nope")
        self.assertTrue(handle_key(m, "p")); self.assertEqual(m.get(j.id).status, Status.PAUSED)
        self.assertTrue(handle_key(m, "r")); self.assertIn(m.get(j.id).status, (Status.QUEUED, Status.ACTIVE))
        self.assertTrue(handle_key(m, "+")); self.assertEqual(m.max_concurrent, 5)
        self.assertTrue(handle_key(m, "-")); self.assertEqual(m.max_concurrent, 4)
        self.assertFalse(handle_key(m, "q"))
        self.assertTrue(handle_key(m, "z"))
        m.cancel(j.id); m.store.close()

    def test_smoke(self):
        dl = os.path.join(self.tmp, "dl"); os.makedirs(dl)
        m = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "t.db"))
        out = smoke(m); self.assertIn("OpenDL", out); m.store.close()


class TestCli(unittest.TestCase):
    def test_version(self):
        from opendl.cli import main
        self.assertEqual(main(["version"]), 0)
        self.assertEqual(main(["--version"]), 0)

    def test_token(self):
        from opendl.cli import main
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
            os.environ, {"OPENDL_STATE_DIR": td}, clear=False
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main(["token"]), 0)
            tok = buf.getvalue().strip()
            self.assertEqual(len(tok), 36)
            token_file = os.path.join(td, "opendl.token")
            self.assertTrue(os.path.isfile(token_file))
            with open(token_file, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), tok)
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                self.assertEqual(main(["token"]), 0)
            self.assertEqual(buf2.getvalue().strip(), tok)
            buf3 = io.StringIO()
            with contextlib.redirect_stdout(buf3):
                self.assertEqual(main(["token", "--new"]), 0)
            new_tok = buf3.getvalue().strip()
            self.assertNotEqual(new_tok, tok)
            self.assertEqual(len(new_tok), 36)
            with open(token_file, encoding="utf-8") as f:
                self.assertEqual(f.read().strip(), new_tok)
            buf4 = io.StringIO()
            with contextlib.redirect_stdout(buf4):
                self.assertEqual(main(["token"]), 0)
            self.assertEqual(buf4.getvalue().strip(), new_tok)
            # `token` is a lookup/generator utility and must not create the DB.
            self.assertFalse(os.path.exists(os.path.join(td, "opendl.db")))


@unittest.skipUnless(aria2c_available(), "aria2c not installed")
class TestAria2Backend(_ServerMixin):
    def test_aria2_download(self):
        p = os.path.join(self.www, "a.bin"); make_file(p, 300000); s = sha256(p)
        dest = os.path.join(self.tmp, "out", "a.bin"); os.makedirs(os.path.dirname(dest))
        from opendl.engine.aria2 import Aria2Engine
        Aria2Engine().download(self.url("a.bin"), dest, connections=4)
        self.assertTrue(os.path.exists(dest)); self.assertEqual(sha256(dest), s)


@unittest.skipUnless(ytdlp_available(), "yt-dlp not installed")
class TestYtDlpBackend(unittest.TestCase):
    def test_ytdlp_simple_direct_file(self):
        # yt-dlp can fetch a direct file URL
        tmp = tempfile.mkdtemp(prefix="opendl-ytdlp-"); self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        www = os.path.join(tmp, "www"); os.makedirs(www); make_file(os.path.join(www, "v.mp4"), 50000)
        httpd, port = start_server(www); self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        from opendl.engine.ytdlp import YtDlpEngine
        dest = os.path.join(tmp, "out", "v.mp4"); os.makedirs(os.path.dirname(dest))
        try:
            out = YtDlpEngine().download(f"http://127.0.0.1:{port}/v.mp4", dest)
            self.assertTrue(os.path.exists(out) and os.path.getsize(out) > 0)
        except DownloadError:
            self.skipTest("yt-dlp could not fetch direct file in this env")


if __name__ == "__main__":
    unittest.main()








class TestSSRFRedirect(TempMixin):
    def test_redirect_guard_blocks_unsafe_target(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        from opendl.core.probe import probe
        TARGET = "http://169.254.169.254/latest/meta-data"

        class Redir(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                self.send_response(302); self.send_header("Location", TARGET); self.end_headers()
            def do_HEAD(self):
                self.send_response(302); self.send_header("Location", TARGET); self.end_headers()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Redir)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)

        seen = []
        def guard(u):
            seen.append(u)
            return not u.startswith("http://169.254.169.254")

        info = probe(f"http://127.0.0.1:{port}/redir", redirect_guard=guard)
        self.assertTrue(seen, "redirect target was not re-validated")
        self.assertIn(TARGET, seen)
        self.assertNotEqual(info.final_url, TARGET, "must not follow to blocked target")

        # core wires `mgr.redirect_guard` into `HttpEngine` + `probe`; `mcp` sets it (SSRF-via-redirect hardening)

