"""Regression tests for B4: credentials at rest, no default creds, no argv secrets, per-user state dir."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

from opendl.core import DownloadManager, default_db_path, default_state_dir
from opendl.core.errors import DownloadError
from opendl.core.store import Store
from opendl.engine.aria2 import Aria2Engine
from opendl.engine.qbittorrent import QBittorrentAdapter, QBittorrentEngine
from opendl.engine.ytdlp import YtDlpEngine


class TestB4CredentialsAndStateDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-b4-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_domain_auth_and_proxy_encrypted_at_rest_in_sqlite(self):
        db_path = os.path.join(self.tmp, "sec.db")
        mgr = DownloadManager(download_dir=self.tmp, db_path=db_path)
        self.addCleanup(mgr.store.close)

        mgr.set_domain_auth(
            "private.example.com",
            username="alice",
            password="SuperSecretPassword!99",
            cookie="sid=VerySecretCookieValue88",
        )
        mgr.update_config(
            proxy_mode="custom",
            proxy_url="http://proxyuser:ProxySecretPass77@proxy.example.com:8080",
        )

        # Raw SQLite settings table AND raw DB file bytes must NOT contain plaintext secrets.
        conn = sqlite3.connect(db_path)
        try:
            rows = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        finally:
            conn.close()

        raw_auth = rows.get("domain_auth", "")
        raw_proxy = rows.get("proxy_url", "")
        self.assertNotIn("SuperSecretPassword!99", raw_auth)
        self.assertNotIn("VerySecretCookieValue88", raw_auth)
        self.assertNotIn("ProxySecretPass77", raw_proxy)

        with open(db_path, "rb") as f:
            raw_bytes = f.read()
        self.assertNotIn(b"SuperSecretPassword!99", raw_bytes)
        self.assertNotIn(b"VerySecretCookieValue88", raw_bytes)
        self.assertNotIn(b"ProxySecretPass77", raw_bytes)

        # Re-opening DB still decrypts credentials for runtime use.
        mgr2 = DownloadManager(download_dir=self.tmp, db_path=db_path)
        self.addCleanup(mgr2.store.close)
        hdrs = mgr2.auth.headers_for("https://private.example.com/file.bin")
        self.assertIn("Basic ", hdrs.get("Authorization", ""))
        self.assertEqual(hdrs.get("Cookie"), "sid=VerySecretCookieValue88")
        self.assertEqual(mgr2.proxy_url, "http://proxyuser:ProxySecretPass77@proxy.example.com:8080")

        # get_config() and store.list_settings() must NOT leak raw secrets.
        cfg = mgr2.get_config()
        self.assertNotIn("ProxySecretPass77", cfg.get("proxy_url", ""))
        self.assertNotIn("SuperSecretPassword!99", json.dumps(cfg))
        self.assertNotIn("VerySecretCookieValue88", json.dumps(cfg))
        listed = json.dumps(mgr2.store.list_settings())
        self.assertNotIn("SuperSecretPassword!99", listed)
        self.assertNotIn("VerySecretCookieValue88", listed)
        self.assertNotIn("ProxySecretPass77", listed)

    def test_legacy_plaintext_sqlite_migrated_and_scrubbed(self):
        db_path = os.path.join(self.tmp, "legacy.db")
        # Create a legacy pre-B4 database with plaintext credentials in settings.
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        legacy_auth = {
            "legacy.example.com": {
                "username": "bob",
                "password": "LegacyPlaintextPassword42",
                "cookie": "tok=LegacyPlaintextCookie42",
                "insecure_tls": False,
            }
        }
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)",
            ("domain_auth", json.dumps(legacy_auth)),
        )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?)",
            ("proxy_url", json.dumps("socks5://bob:LegacyProxyPass42@127.0.0.1:1080")),
        )
        conn.commit()
        conn.close()

        # Opening Store must migrate plaintext -> encrypted and scrub DB file.
        store = Store(db_path)
        self.addCleanup(store.close)

        # Decrypted values must still be readable via get_setting.
        dec_auth = store.get_setting("domain_auth", {})
        self.assertEqual(dec_auth["legacy.example.com"]["password"], "LegacyPlaintextPassword42")
        self.assertEqual(dec_auth["legacy.example.com"]["cookie"], "tok=LegacyPlaintextCookie42")
        self.assertEqual(
            store.get_setting("proxy_url", ""),
            "socks5://bob:LegacyProxyPass42@127.0.0.1:1080",
        )

        # Raw SQLite rows & file bytes must NOT contain plaintext anymore.
        conn = sqlite3.connect(db_path)
        try:
            rows = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        finally:
            conn.close()
        self.assertNotIn("LegacyPlaintextPassword42", rows["domain_auth"])
        self.assertNotIn("LegacyPlaintextCookie42", rows["domain_auth"])
        self.assertNotIn("LegacyProxyPass42", rows["proxy_url"])

        with open(db_path, "rb") as f:
            blob = f.read()
        wal = db_path + "-wal"
        if os.path.exists(wal):
            with open(wal, "rb") as f:
                blob += f.read()
        self.assertNotIn(b"LegacyPlaintextPassword42", blob)
        self.assertNotIn(b"LegacyPlaintextCookie42", blob)
        self.assertNotIn(b"LegacyProxyPass42", blob)

    def test_qbittorrent_has_no_default_admin_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENDL_QBITTORRENT_USER", None)
            os.environ.pop("OPENDL_QBITTORRENT_PASS", None)
            adapter = QBittorrentAdapter()
            self.assertNotEqual(adapter.username, "admin")
            self.assertNotEqual(adapter.password, "adminadmin")
            self.assertIsNone(adapter.username)
            self.assertIsNone(adapter.password)
            with self.assertRaises(DownloadError):
                adapter.login()

            eng = QBittorrentEngine()
            self.assertIsNone(eng.username)
            self.assertIsNone(eng.password)
            with self.assertRaises(DownloadError):
                eng.download("magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567", os.path.join(self.tmp, "t"))

    def test_aria2_keeps_rpc_secret_and_proxy_out_of_argv(self):
        captured_argv = []
        captured_conf_text = []

        class _FakeProc:
            returncode = 0

            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        def fake_popen(args, **kwargs):
            captured_argv.extend(args)
            for a in args:
                if a.startswith("--conf-path="):
                    conf_path = a.split("=", 1)[1]
                    if os.path.isfile(conf_path):
                        with open(conf_path, encoding="utf-8") as f:
                            captured_conf_text.append(f.read())
            return _FakeProc()

        dest = os.path.join(self.tmp, "out.bin")
        with open(dest, "wb") as f:
            f.write(b"ok")

        eng = Aria2Engine(binary="aria2c")
        rpc_calls = []

        def fake_rpc(port, secret, method, params):
            rpc_calls.append((method, secret))
            if method == "aria2.getVersion":
                return {"version": "1.37.0"}
            if method == "aria2.addUri":
                return "gid1"
            if method == "aria2.tellStatus":
                return {"status": "complete", "totalLength": "2", "completedLength": "2", "files": [{"path": dest}]}
            return "OK"

        with mock.patch("opendl.engine.aria2.shutil.which", return_value="/usr/bin/aria2c"), \
             mock.patch("opendl.engine.aria2.subprocess.Popen", side_effect=fake_popen), \
             mock.patch.object(eng, "_rpc", side_effect=fake_rpc):
            eng.download(
                "https://example.com/out.bin",
                dest,
                proxy_mode="custom",
                proxy_url="http://u:AriaProxySecret@proxy.example.com:8080",
            )

        self.assertTrue(captured_argv)
        joined = " ".join(captured_argv)
        self.assertNotIn("--rpc-secret", joined)
        self.assertNotIn("AriaProxySecret", joined)
        self.assertIn("--conf-path=", joined)
        # Verify secret and proxy were passed via the config file, and temp file was cleaned up.
        self.assertTrue(captured_conf_text)
        self.assertIn("rpc-secret=", captured_conf_text[0])
        self.assertIn("AriaProxySecret", captured_conf_text[0])
        conf_paths = [a.split("=", 1)[1] for a in captured_argv if a.startswith("--conf-path=")]
        for cp in conf_paths:
            self.assertFalse(os.path.exists(cp), f"temp config file not removed: {cp}")

    def test_ytdlp_keeps_headers_and_proxy_out_of_argv(self):
        captured_argv = []
        captured_files = []

        dest = os.path.join(self.tmp, "video.mp4")

        class _FakeProc:
            returncode = 0
            stdout = iter(["[download] 100% of 1.00KiB\n"])

            def poll(self):
                return 0

            def wait(self, timeout=None):
                with open(dest, "wb") as f:
                    f.write(b"video-data")
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        def fake_popen(args, **kwargs):
            captured_argv.extend(args)
            for i, a in enumerate(args):
                if a in ("--config-locations", "--batch-file") and i + 1 < len(args):
                    p = args[i + 1]
                    if os.path.isfile(p):
                        with open(p, encoding="utf-8") as f:
                            captured_files.append((a, p, f.read()))
            return _FakeProc()

        eng = YtDlpEngine(binary="yt-dlp")
        with mock.patch("opendl.engine.ytdlp.shutil.which", return_value="/usr/bin/yt-dlp"), \
             mock.patch("opendl.engine.ytdlp.subprocess.Popen", side_effect=fake_popen):
            eng.download(
                "https://example.com/watch?v=1&token=UrlTokenSecret",
                dest,
                headers={"Authorization": "Bearer HeaderSecret123", "Cookie": "s=CookieSecret123"},
                proxy_mode="custom",
                proxy_url="http://u:YtdlpProxySecret@proxy.example.com:8080",
            )

        joined = " ".join(captured_argv)
        self.assertNotIn("HeaderSecret123", joined)
        self.assertNotIn("CookieSecret123", joined)
        self.assertNotIn("YtdlpProxySecret", joined)
        self.assertNotIn("UrlTokenSecret", joined)
        self.assertTrue(captured_files)
        for _flag, p, _txt in captured_files:
            self.assertFalse(os.path.exists(p), f"temp file not cleaned up: {p}")

    def test_default_state_dir_is_never_inside_source_checkout(self):
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        clean_env = {k: v for k, v in os.environ.items() if k not in ("OPENDL_HOME", "OPENDL_STATE_DIR")}
        with mock.patch.dict(os.environ, clean_env, clear=True):
            st_dir = os.path.abspath(default_state_dir())
            db = os.path.abspath(default_db_path())
        norm_repo = os.path.normcase(repo_root)
        norm_state = os.path.normcase(st_dir)
        self.assertNotEqual(norm_state, norm_repo)
        self.assertFalse(norm_state.startswith(norm_repo + os.sep), f"state dir inside checkout: {st_dir}")
        self.assertFalse(os.path.normcase(db).startswith(norm_repo + os.sep), f"db inside checkout: {db}")

    def test_write_service_keeps_token_out_of_argv(self):
        from opendl.extras.integrations import write_service
        inst = write_service(name="opendl", root=self.tmp, port=9000, dry_run=False, dest_dir=self.tmp, token="SvcSecret999")
        self.assertNotIn("--token", inst.get("command", ""))
        self.assertNotIn("SvcSecret999", inst.get("windows_scheduled_task", ""))
        with open(inst["written"], encoding="utf-8") as f:
            txt = f.read()
        self.assertNotIn("--token", txt)


if __name__ == "__main__":
    unittest.main()
