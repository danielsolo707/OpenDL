"""Tests for opendl.extras.integrations (per-domain rules, quotas, auth, SSH/service)."""
from __future__ import annotations

import os
import tempfile
import time
import unittest

from opendl.extras.integrations import (
    BandwidthScheduler, DomainAuth, PerDomainLimiter, Quota, aria2_torrent_args,
    connect_remote, cosign_available, cosign_verify, domain_of, ffmpeg_available,
    ffmpeg_convert, gpg_available, gpg_verify, in_time_window, ssh_tunnel_command,
    write_service, ytdlp_postprocess,
)


class TestPerDomainRate(unittest.TestCase):
    def test_domain_of(self):
        self.assertEqual(domain_of("http://Example.com:8080/x"), "example.com"); self.assertEqual(domain_of("x"), "")

    def test_per_domain_limiter(self):
        r = PerDomainLimiter(default=0, per_domain={"example.com": 10000})
        r.acquire("http://example.com/x", 5000); r.acquire("http://other.com/x", 5000)
        self.assertEqual(r._limiters["example.com"].rate, 10000); self.assertEqual(r._limiters["other.com"].rate, 0)
        r.set_domain("other.com", 5000); self.assertEqual(r._limiters["other.com"].rate, 5000)


class TestDomainAuth(unittest.TestCase):
    def test_headers_cookie_basic(self):
        a = DomainAuth(); a.add_header("example.com", "X-Api-Key", "k"); a.add_cookie("example.com", "s=1"); a.add_basic("example.com", "u", "p")
        h = a.headers_for("http://example.com/f", {"User-Agent": "x"})
        self.assertEqual(h["X-Api-Key"], "k"); self.assertEqual(h["Cookie"], "s=1"); self.assertTrue(h["Authorization"].startswith("Basic "))
        self.assertIn("User-Agent", h); self.assertNotIn("Cookie", a.headers_for("http://other.com/x"))

    def test_proxy_no_proxy_tls(self):
        a = DomainAuth(); a.proxy = {"https": "http://proxy:8080", "*": "http://all:3128"}; a.no_proxy = ["internal"]
        self.assertEqual(a.proxy_for("https://example.com"), "http://proxy:8080")
        self.assertIsNone(a.proxy_for("http://internal/x")); self.assertEqual(a.proxy_for("http://x"), "http://all:3128")
        env = a.proxy_env(); self.assertIn("HTTPS_PROXY", env); self.assertIn("NO_PROXY", env)
        self.assertTrue(a.tls_verify_for("http://x")); a.insecure_tls_domains.add("bad.com"); self.assertFalse(a.tls_verify_for("http://bad.com/x"))


class TestBandwidthQuota(unittest.TestCase):
    def test_in_time_window(self):
        import time as _t
        now = _t.struct_time((2026, 1, 1, 23, 30, 0, 3, 1, -1))
        self.assertTrue(in_time_window("22:00", "06:00", now)); self.assertFalse(in_time_window("09:00", "17:00", now))
        self.assertTrue(in_time_window(None, None))

    def test_bandwidth_scheduler(self):
        import time as _t
        b = BandwidthScheduler(inside_limit=1000000, outside_limit=100000, start_hm="22:00", stop_hm="06:00")
        night = _t.struct_time((2026, 1, 1, 23, 0, 0, 3, 1, -1)); day = _t.struct_time((2026, 1, 1, 10, 0, 0, 3, 1, -1))
        self.assertEqual(b.current_limit(night), 1000000); self.assertEqual(b.current_limit(day), 100000)

    def test_quota(self):
        q = Quota(total_bytes=1000); self.assertTrue(q.allow(600)); q.add(600); self.assertFalse(q.allow(600)); self.assertEqual(q.remaining(), 400)
        q0 = Quota(total_bytes=0); self.assertTrue(q0.allow(10**9))
        qp = Quota(total_bytes=100, period_seconds=1); qp.add(100); self.assertFalse(qp.allow(1)); time.sleep(1.05); self.assertTrue(qp.allow(1))


class TestBitTorrent(unittest.TestCase):
    def test_aria2_torrent_args(self):
        args = aria2_torrent_args(seed_time=0, seed_ratio=0.0, enable_dht=True, enable_lpd=False, enable_pex=True,
                                  tracker=["http://tr1/announce"], bt_web_seed="http://seed/x", max_upload_limit=1000, listen_port=6881, dht_port=6881)
        s = " ".join(args); self.assertIn("--seed-time=0", s); self.assertIn("--seed-ratio=0.0", s); self.assertIn("--enable-dht=true", s); self.assertIn("--bt-enable-lpd=false", s)
        self.assertIn("--bt-tracker=http://tr1/announce", s); self.assertIn("--bt-web-seed=http://seed/x", s); self.assertIn("--max-upload-limit=1000", s); self.assertIn("--listen-port=6881", s)


class TestGpgCosign(unittest.TestCase):
    def test_available_flags_and_false_paths(self):
        self.assertIsInstance(gpg_available(), bool); self.assertIsInstance(cosign_available(), bool)
        self.assertFalse(gpg_verify("/nonexistent", "/nonexistent.sig")); self.assertFalse(cosign_verify("/nonexistent", "/nonexistent.sig"))


class TestFfmpeg(unittest.TestCase):
    def test_available_and_false_paths(self):
        self.assertIsInstance(ffmpeg_available(), bool)
        self.assertFalse(ffmpeg_convert("/nonexistent", "/tmp/x.mp3", ["-vn"])); self.assertFalse(ytdlp_postprocess("/nonexistent", "/tmp/x.mp3"))


class TestServiceConnect(unittest.TestCase):
    def test_write_service_dry_and_install(self):
        import shutil
        d = write_service(name="opendl", root="D", port=9000, dry_run=True); self.assertIn("systemd_user_unit", d)
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        inst = write_service(name="opendl", root="D", port=9000, dry_run=False, dest_dir=tmp, token="SECRET123")
        self.assertIn("written", inst); self.assertTrue(os.path.exists(inst["written"]))
        with open(inst["written"], encoding="utf-8") as _f:
            self.assertIn("SECRET123", _f.read())

    def test_ssh_tunnel_and_connect_remote(self):
        cmd = ssh_tunnel_command(18000, "example.com", remote_port=8000, ssh_user="me", key="/k")
        self.assertIn("-N", cmd); self.assertIn("-L", cmd); self.assertIn("18000:127.0.0.1:8000", cmd); self.assertIn("me@example.com", cmd); self.assertIn("-i /k", cmd)
        r = connect_remote("example.com:8000", token="t", local_port=18000, ssh_user="me")
        self.assertEqual(r["base_url"], "http://127.0.0.1:18000"); self.assertIn("tunnel_command", r); self.assertEqual(r["headers"]["Authorization"], "Bearer t"); self.assertIn("never expose publicly", r["note"])


class TestTuiSearch(unittest.TestCase):
    def test_search_jobs(self):
        import shutil
        from opendl.core import DownloadManager
        from opendl.core.model import Job, Status
        from opendl.tui import search_jobs
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        m = DownloadManager(download_dir=d, db_path=os.path.join(d, "t.db"))
        self.addCleanup(m.store.close)
        m.store.upsert_job(Job(url="http://example.com/alpha.zip", filename="alpha.zip", status=Status.COMPLETED))
        m.store.upsert_job(Job(url="http://example.com/beta.iso", filename="beta.iso", status=Status.QUEUED))
        self.assertEqual(len(search_jobs(m, "alpha")), 1)
        self.assertEqual(search_jobs(m, "gamma"), [])


if __name__ == "__main__":
    unittest.main()
