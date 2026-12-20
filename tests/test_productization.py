import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opendl.cli import main
from opendl.core.doctor import format_doctor, run_doctor
from opendl.core.telemetry import record_event, telemetry_enabled
from opendl.core.updates import is_newer, verify_checksums, write_checksums


class ProductizationTests(unittest.TestCase):
    def test_doctor_report_shape_and_no_secret_leak(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(
            os.environ,
            {"OPENDL_STATE_DIR": td, "OPENDL_TOKEN": "secret-token-value", "OPENDL_QBITTORRENT_URL": "http://127.0.0.1:9"},
            clear=False,
        ):
            report = run_doctor(download_dir=td)
            text = format_doctor(report)
            self.assertIn("python", {c["name"] for c in report["checks"]})
            self.assertNotIn("secret-token-value", json.dumps(report))
            self.assertIn("OpenDL doctor", text)

    def test_update_version_compare(self):
        self.assertTrue(is_newer("0.2.0", "0.1.0"))
        self.assertTrue(is_newer("v1.0", "0.9.9"))
        self.assertFalse(is_newer("0.1.0", "0.1.0"))

    def test_checksum_roundtrip_and_tamper_detection(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            artifact = Path(td) / "opendl.whl"
            artifact.write_bytes(b"wheel-bytes")
            sums = Path(td) / "SHA256SUMS"
            write_checksums([str(artifact)], str(sums))
            self.assertTrue(verify_checksums(str(sums))["ok"])
            artifact.write_bytes(b"tampered")
            self.assertFalse(verify_checksums(str(sums))["ok"])

    def test_telemetry_off_by_default_and_redacts_fields(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertFalse(telemetry_enabled())
                self.assertFalse(record_event("app_start", state_dir=td))
            with mock.patch.dict(os.environ, {"OPENDL_TELEMETRY": "1"}, clear=True):
                self.assertTrue(record_event(
                    "download_failed",
                    {"backend": "http", "error_class": "timeout", "url": "https://secret.example/file"},
                    state_dir=td,
                ))
            payload = (Path(td) / "telemetry.jsonl").read_text(encoding="utf-8")
            self.assertNotIn("secret.example", payload)
            self.assertIn("download_failed", payload)

    def test_extension_manifests_are_mv3_loopback_only_and_buildable(self):
        import importlib.util
        import tempfile
        import zipfile
        root = Path(__file__).resolve().parents[1]
        chrome = json.loads((root / "extension" / "manifest.chrome.json").read_text(encoding="utf-8"))
        firefox = json.loads((root / "extension" / "manifest.firefox.json").read_text(encoding="utf-8"))
        expected_loopback_hosts = {"http://127.0.0.1/*", "http://localhost/*", "http://[::1]/*"}
        expected_hosts = expected_loopback_hosts | {"http://*/*", "https://*/*"}
        for browser, manifest in (("chrome", chrome), ("firefox", firefox)):
            self.assertEqual(manifest["manifest_version"], 3, browser)
            for perm in ("contextMenus", "storage", "activeTab", "downloads", "alarms", "notifications", "nativeMessaging", "scripting"):
                self.assertIn(perm, manifest["permissions"], browser)
            self.assertEqual(set(manifest["host_permissions"]), expected_hosts, browser)
            self.assertEqual(manifest["action"]["default_popup"], "popup.html", browser)
            self.assertEqual(manifest["options_page"], "options.html", browser)
        # Chrome MV3 uses a service worker; Firefox MV3 does not support it.
        self.assertEqual(chrome["background"], {"service_worker": "background.js"})
        self.assertNotIn("browser_specific_settings", chrome)
        self.assertEqual(firefox["background"], {"scripts": ["shared.js", "background.js"]})
        self.assertIn("browser_specific_settings", firefox)
        shared = (root / "extension" / "shared.js").read_text(encoding="utf-8")
        self.assertIn("only connects to a loopback", shared)
        self.assertIn("Authorization", shared)
        self.assertIn("storage.local.set", shared)
        self.assertIn("isSupportedDownloadUrl", shared)
        self.assertIn("browser_headers", shared)
        self.assertIn("autoIntercept: stored.autoIntercept !== false", shared)
        self.assertIn("toggleIgnoredDomain", shared)
        background = (root / "extension" / "background.js").read_text(encoding="utf-8")
        self.assertIn('typeof importScripts === "function"', background)
        self.assertIn("contextMenus.removeAll", background)
        self.assertIn("EXT.alarms.create", background)
        self.assertIn("downloads.onCreated", background)
        self.assertIn("EXT.downloads.pause", background)
        self.assertIn("EXT.downloads.resume", background)
        options = (root / "extension" / "options.js").read_text(encoding="utf-8")
        self.assertIn("readFormSettings", options)
        self.assertIn('api("/api/version", {}, candidate)', options)

        spec = importlib.util.spec_from_file_location("build_extension", root / "scripts" / "build_extension.py")
        assert spec and spec.loader
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory() as td:
            built = builder.build_extension(td)
            for browser, manifest in (("chrome", chrome), ("firefox", firefox)):
                zpath = Path(built[browser]["zip"])
                self.assertTrue(zpath.is_file())
                with zipfile.ZipFile(zpath) as zf:
                    names = set(zf.namelist())
                    for asset in (
                        "manifest.json",
                        "shared.js",
                        "background.js",
                        "content_pair.js",
                        "overlay_dialog.js",
                        "style.css",
                        "popup.html",
                        "popup.js",
                        "options.html",
                        "options.js",
                        "confirm.html",
                        "confirm.js",
                        "icons/icon-16.png",
                        "icons/icon-48.png",
                        "icons/icon-128.png",
                    ):
                        self.assertIn(asset, names)
                    self.assertEqual(json.loads(zf.read("manifest.json")), manifest)
        # Verify optional cookies permission, nativeMessaging, deterministic Chrome key, & clean popup
        import base64
        import hashlib
        from opendl.web.native_host import DEFAULT_CHROME_EXTENSION_ID, DEFAULT_FIREFOX_EXTENSION_ID

        self.assertIn("cookies", chrome.get("optional_permissions", []))
        self.assertIn("cookies", firefox.get("optional_permissions", []))
        self.assertEqual(firefox["browser_specific_settings"]["gecko"]["id"], DEFAULT_FIREFOX_EXTENSION_ID)
        pub_der = base64.b64decode(chrome["key"])
        derived_id = "".join(chr(ord("a") + int(ch, 16)) for ch in hashlib.sha256(pub_der).digest()[:16].hex())
        self.assertEqual(derived_id, DEFAULT_CHROME_EXTENSION_ID)
        for browser, manifest in (("chrome", chrome), ("firefox", firefox)):
            self.assertIn("notifications", manifest["permissions"], browser)
            self.assertIn("nativeMessaging", manifest["permissions"], browser)
            cs = manifest.get("content_scripts") or []
            self.assertEqual(len(cs), 2, browser)
            self.assertEqual(set(cs[0]["matches"]), expected_loopback_hosts, browser)
            self.assertEqual(cs[0]["js"], ["content_pair.js"], browser)
            self.assertEqual(set(cs[1]["matches"]), {"http://*/*", "https://*/*"}, browser)
            self.assertEqual(cs[1]["js"], ["overlay_dialog.js"], browser)
            self.assertIs(cs[1]["all_frames"], False, browser)
        popup_html = (root / "extension" / "popup.html").read_text(encoding="utf-8")
        self.assertNotIn("Send link manually", popup_html)
        self.assertNotIn("Send to OpenDL", popup_html)
        self.assertNotIn("Recent transfers", popup_html)
        self.assertNotIn("recentCard", popup_html)
        confirm_html = (root / "extension" / "confirm.html").read_text(encoding="utf-8")
        self.assertIn("New download", confirm_html)
        self.assertIn("Save to", confirm_html)
        self.assertIn("File name", confirm_html)
        self.assertIn("browseBtn", confirm_html)
        self.assertIn("sizeInfo", confirm_html)
        self.assertIn("dupBanner", confirm_html)
        self.assertIn("File already exists", confirm_html)
        self.assertIn("Download", confirm_html)
        self.assertNotIn("Use Browser", confirm_html)
        self.assertNotIn("Source URL", confirm_html)
        overlay_js = (root / "extension" / "overlay_dialog.js").read_text(encoding="utf-8")
        self.assertIn("width: 580px", overlay_js)
        self.assertIn("dupBanner", overlay_js)
        self.assertIn("OPENDL_CHECK_DUPLICATE", overlay_js)
        self.assertIn("confirmBeforeDownload: stored.confirmBeforeDownload !== false", shared)

    def test_daemon_meta_sanitizer_allows_safe_browser_headers_and_referer(self):
        from opendl.web.daemon import _BadRequest, _sanitize_daemon_meta

        clean = _sanitize_daemon_meta(
            {"origin": "web", "actor": "browser-extension", "browser_headers": True, "referer": "https://example.com/page"},
            {},
            allow_exec_hooks=False,
        )
        self.assertEqual(clean["browser_headers"], True)
        self.assertEqual(clean["referer"], "https://example.com/page")

        with self.assertRaises(_BadRequest):
            _sanitize_daemon_meta({"browser_headers": "yes"}, {}, allow_exec_hooks=False)
        with self.assertRaises(_BadRequest):
            _sanitize_daemon_meta({"referer": "javascript:alert(1)"}, {}, allow_exec_hooks=False)
        with self.assertRaises(_BadRequest):
            _sanitize_daemon_meta({"referer": "https://example.com/\r\nX-Injected: 1"}, {}, allow_exec_hooks=False)

    def test_doctor_optional_dependency_hints_use_correct_distribution(self):
        from opendl.core import doctor as doctor_mod

        def fake_find_spec(name):
            return object() if name == "yt_dlp" else None

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(
            os.environ,
            {"OPENDL_STATE_DIR": td, "OPENDL_QBITTORRENT_URL": "http://127.0.0.1:9"},
            clear=False,
        ), mock.patch.object(
            doctor_mod.importlib.util, "find_spec", side_effect=fake_find_spec
        ), mock.patch.object(
            doctor_mod.shutil, "which", return_value=None
        ):
            report = run_doctor(download_dir=td)
            text = format_doctor(report)
        checks = {c["name"]: c for c in report["checks"]}
        self.assertEqual(checks["cli_path"]["status"], "warn")
        self.assertEqual(checks["database"]["status"], "info")
        self.assertEqual(checks["daemon_token"]["status"], "info")
        self.assertEqual(checks["aria2c"]["status"], "info")
        self.assertEqual(checks["yt-dlp"]["status"], "info")
        self.assertIn("yt_dlp", checks["yt-dlp"]["detail"])
        self.assertEqual(checks["qbittorrent"]["status"], "info")
        self.assertEqual(checks["rich_tui"]["status"], "info")
        self.assertIn("opendl-cli[tui]", checks["rich_tui"]["action"])
        self.assertEqual(checks["mcp"]["status"], "info")
        self.assertIn("opendl-cli[mcp]", checks["mcp"]["action"])
        self.assertIn("optional/info", text)
        self.assertEqual(report["summary"]["fail"], 0)

    def test_doctor_cli_path_reports_venv_scripts_dir(self):
        # Inside a venv whose bin/ is not on PATH, doctor must point at the
        # venv's real scripts dir, not guess ~/.local/bin.
        from opendl.core import doctor as doctor_mod

        venv = os.path.join(tempfile.gettempdir(), "opendl-fake-venv")
        scripts_dir = os.path.join(venv, "Scripts" if os.name == "nt" else "bin")
        exe_name = "opendl.exe" if os.name == "nt" else "opendl"
        with mock.patch.object(doctor_mod.shutil, "which", return_value=None), mock.patch.object(
            doctor_mod.sys, "prefix", venv
        ), mock.patch.object(
            doctor_mod.sys, "base_prefix", os.path.join(tempfile.gettempdir(), "opendl-fake-base")
        ), mock.patch.object(
            doctor_mod.sysconfig, "get_path", return_value=scripts_dir
        ), mock.patch.object(
            doctor_mod.os.path, "isfile", return_value=True
        ):
            check = doctor_mod._cli_path_check()
        self.assertEqual(check.status, "warn")
        self.assertIn(os.path.join(scripts_dir, exe_name), check.detail)
        self.assertIn(scripts_dir, check.action)
        self.assertIn(venv, check.action)
        self.assertNotIn(os.path.join("~", ".local", "bin"), check.detail + check.action)

    def test_web_command_reopens_already_running_daemon(self):
        import contextlib
        import io
        from opendl.web import daemon as daemon_mod
        buf = io.StringIO()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(
            os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_NO_BROWSER": "0"}, clear=False
        ), mock.patch.object(
            daemon_mod,
            "discover_running_daemon",
            return_value={"pid": 4242, "port": 1700, "url": "http://127.0.0.1:1700"},
        ), mock.patch.object(
            daemon_mod, "serve", side_effect=AssertionError("serve should not be called")
        ), mock.patch(
            "webbrowser.open", return_value=True
        ) as m_open, contextlib.redirect_stdout(buf):
            rc = main(["web", "--port", "1700"])
        self.assertEqual(rc, 0)
        self.assertIn("already running", buf.getvalue().lower())
        m_open.assert_called_once_with("http://127.0.0.1:1700/")

    def test_doctor_ready_status_message_when_clean(self):
        from opendl.core import doctor as doctor_mod
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(
            os.environ,
            {"OPENDL_STATE_DIR": td, "OPENDL_QBITTORRENT_URL": "http://127.0.0.1:9"},
            clear=False,
        ), mock.patch.object(doctor_mod.shutil, "which", return_value="/usr/local/bin/opendl"):
            report = run_doctor(download_dir=td)
            text = format_doctor(report)
        self.assertEqual(report["summary"]["fail"], 0)
        self.assertEqual(report["summary"]["warn"], 0)
        self.assertIn("Ready to use!", text)

    def test_cli_doctor_json_exit_code(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.dict(
            os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_QBITTORRENT_URL": "http://127.0.0.1:9"}, clear=False
        ):
            self.assertEqual(main(["doctor", "--json"]), 0)


if __name__ == "__main__":
    unittest.main()


class ReliabilityProductizationTests(unittest.TestCase):
    def test_qbittorrent_offline_error_is_actionable(self):
        from opendl.core.errors import DownloadError
        from opendl.engine.qbittorrent import QBittorrentEngine
        engine = QBittorrentEngine(base_url="http://127.0.0.1:9", username="u", password="p")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            with self.assertRaises(DownloadError) as ctx:
                engine.download("magnet:?xt=urn:btih:" + "a" * 40, os.path.join(td, "x.iso"))
            self.assertIn("qBittorrent unavailable", str(ctx.exception))

    def test_qbittorrent_speed_limit_is_applied(self):
        # Real-world test found per-job speed limits were silently ignored by
        # the qBittorrent backend (20 MiB local-peer download ignored a 2 MB/s cap).
        import opendl.engine.qbittorrent as qb_mod

        calls = {}

        class FakeAdapter:
            def __init__(self, *a, **k):
                self.info = None

            def login(self):
                return True

            def list_torrents(self):
                return [self.info] if self.info else []

            def add_torrent_url(self, url, save_path=""):
                self.info = {
                    "hash": "a" * 40, "state": "uploading", "progress": 1.0,
                    "size": 4, "completed": 4, "save_path": save_path,
                    "name": "x.iso", "content_path": os.path.join(save_path, "x.iso"),
                }
                Path(save_path, "x.iso").write_bytes(b"data")
                return True

            def torrent_info(self, hashes):
                return [self.info] if self.info else []

            def set_download_limit(self, hashes, limit):
                calls["limit"] = (hashes, limit)

        engine = qb_mod.QBittorrentEngine(
            base_url="http://127.0.0.1:9", username="u", password="p")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.object(
            qb_mod, "QBittorrentAdapter", FakeAdapter
        ):
            out = engine.download(
                "magnet:?xt=urn:btih:" + "a" * 40,
                os.path.join(td, "x.iso"), speed_limit=2_000_000)
            self.assertTrue(os.path.isfile(out))
        self.assertEqual(calls.get("limit"), ("a" * 40, 2_000_000))

    def test_qbittorrent_unregistered_torrent_error_hints_url_fetch(self):
        # When qBittorrent cannot fetch a .torrent URL itself (e.g. its proxy
        # settings), the torrent never registers; the error must say so.
        import opendl.engine.qbittorrent as qb_mod
        from opendl.core.errors import DownloadError

        class FakeAdapter:
            def __init__(self, *a, **k):
                pass

            def login(self):
                return True

            def list_torrents(self):
                return []

            def add_torrent_url(self, url, save_path=""):
                return True

        engine = qb_mod.QBittorrentEngine(
            base_url="http://127.0.0.1:9", username="u", password="p")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td, mock.patch.object(
            qb_mod, "QBittorrentAdapter", FakeAdapter
        ), mock.patch.object(qb_mod.time, "sleep", lambda *_: None):
            with self.assertRaises(DownloadError) as ctx:
                engine.download(
                    "https://example.com/file.torrent", os.path.join(td, "x.iso"))
            self.assertIn("fetch the .torrent", str(ctx.exception))

    def test_concurrent_jobs_and_restart_recovery(self):
        from opendl.core import DownloadManager
        from opendl.core.model import Status
        from tests.rangeserver import start_server
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            src = Path(td) / "src"; src.mkdir()
            for i in range(3):
                (src / f"file{i}.bin").write_bytes((f"payload-{i}-".encode()) * 5000)
            httpd, port = start_server(str(src))
            try:
                dl = Path(td) / "dl"; db = str(Path(td) / "opendl.db")
                mgr = DownloadManager(download_dir=str(dl), db_path=db, max_concurrent=3, auto_categorize=False)
                jobs = [mgr.add(f"http://127.0.0.1:{port}/file{i}.bin") for i in range(3)]
                mgr.start()
                try:
                    for job in jobs:
                        self.assertTrue(mgr.wait([job.id], timeout=30))
                        self.assertEqual(mgr.get(job.id).status, Status.COMPLETED)
                finally:
                    mgr.stop(); mgr.store.close()
                mgr2 = DownloadManager(download_dir=str(dl), db_path=db, auto_categorize=False)
                try:
                    self.assertEqual(len(mgr2.list()), 3)
                    self.assertTrue(all(j.status == Status.COMPLETED for j in mgr2.list()))
                finally:
                    mgr2.store.close()
            finally:
                httpd.shutdown()

    def test_doctor_reports_unwritable_download_dir(self):
        from opendl.core.doctor import _writable_dir
        with mock.patch("opendl.core.doctor.os.makedirs", side_effect=PermissionError("denied")):
            check = _writable_dir("/definitely/not/writable", "download_dir")
            self.assertEqual(check.status, "fail")
            self.assertIn("permissions", check.action)

    def test_update_check_404_means_no_published_release(self):
        import urllib.error
        from opendl.core.updates import check_for_update
        err = urllib.error.HTTPError("https://example.invalid", 404, "Not Found", {}, None)
        with mock.patch("opendl.core.updates.urllib.request.urlopen", side_effect=err):
            result = check_for_update("https://example.invalid/releases/latest")
        self.assertIsNone(result["error"])
        self.assertFalse(result["update_available"])
        self.assertIn("No published", result["message"])

    def test_token_reveal_is_loopback_and_csrf_protected(self):
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from opendl.core import DownloadManager
        from opendl.core.net import urlopen_safe
        from opendl.web.daemon import _make_handler
        from opendl.web.dashboard import DASHBOARD_HTML

        self.assertIn("pairExtBtn", DASHBOARD_HTML)
        self.assertIn("extPairBanner", DASHBOARD_HTML)
        self.assertIn("/api/token_reveal", DASHBOARD_HTML)
        self.assertIn("OPENDL_PAIR_EXTENSION", DASHBOARD_HTML)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            mgr = DownloadManager(download_dir=td, db_path=os.path.join(td, "tok.db"))
            self.addCleanup(mgr.store.close)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "reveal-secret-tok"))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            base = f"http://127.0.0.1:{srv.server_address[1]}"

            # Login to get HttpOnly cookie
            login_req = urllib.request.Request(
                f"{base}/api/auth/login",
                data=json.dumps({"token": "reveal-secret-tok"}).encode(),
                headers={"Content-Type": "application/json", "X-OpenDL-CSRF": "1"},
                method="POST",
            )
            with urlopen_safe(login_req, timeout=5) as r:
                sc = r.headers.get("Set-Cookie") or ""
            cookie_pair = sc.split(";", 1)[0]

            # Cookie without CSRF header is rejected (403)
            bad_req = urllib.request.Request(
                f"{base}/api/token_reveal",
                data=b"{}",
                headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_csrf:
                urlopen_safe(bad_req, timeout=5)
            self.assertEqual(ctx_csrf.exception.code, 403)

            # Cookie with CSRF header succeeds on loopback
            ok_req = urllib.request.Request(
                f"{base}/api/token_reveal",
                data=b"{}",
                headers={"Content-Type": "application/json", "Cookie": cookie_pair, "X-OpenDL-CSRF": "1"},
                method="POST",
            )
            with urlopen_safe(ok_req, timeout=5) as r2:
                body = json.loads(r2.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual(body["token"], "reveal-secret-tok")
            self.assertTrue(body["daemon_url"].startswith("http://127.0.0.1:"))

            # Mint one-time dashboard sign-in URL requires Bearer auth (cookie rejected)
            mint_cookie_req = urllib.request.Request(
                f"{base}/api/auth/mint_pair",
                data=b"{}",
                headers={"Content-Type": "application/json", "Cookie": cookie_pair, "X-OpenDL-CSRF": "1"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_mc:
                urlopen_safe(mint_cookie_req, timeout=5)
            self.assertEqual(ctx_mc.exception.code, 403)

            mint_bearer_req = urllib.request.Request(
                f"{base}/api/auth/mint_pair",
                data=b"{}",
                headers={"Content-Type": "application/json", "Authorization": "Bearer reveal-secret-tok"},
                method="POST",
            )
            with urlopen_safe(mint_bearer_req, timeout=5) as r_mint:
                minted = json.loads(r_mint.read().decode("utf-8"))
            self.assertTrue(minted["ok"])
            self.assertIn("#pair=", minted["url"])
            pair_use = urllib.request.Request(
                f"{base}/api/auth/pair",
                data=json.dumps({"code": minted["code"]}).encode(),
                headers={"Content-Type": "application/json", "X-OpenDL-CSRF": "1"},
                method="POST",
            )
            with urlopen_safe(pair_use, timeout=5) as r_pair:
                self.assertTrue(json.loads(r_pair.read().decode("utf-8"))["ok"])

            # Probe endpoint resolves real Content-Disposition filename for extensionless URLs
            import http.server

            class _CdHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def do_HEAD(self):
                    self.send_response(200)
                    self.send_header("Content-Disposition", 'attachment; filename="OpenDL-main.zip"')
                    self.send_header("Content-Length", "4096")
                    self.end_headers()

            cd_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CdHandler)
            threading.Thread(target=cd_srv.serve_forever, daemon=True).start()
            self.addCleanup(cd_srv.server_close)
            self.addCleanup(cd_srv.shutdown)
            probe_req = urllib.request.Request(
                f"{base}/api/probe",
                data=json.dumps({"url": f"http://127.0.0.1:{cd_srv.server_address[1]}/zip/refs/heads/main"}).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer reveal-secret-tok"},
                method="POST",
            )
            with urlopen_safe(probe_req, timeout=5) as r_probe:
                probed = json.loads(r_probe.read().decode("utf-8"))
            self.assertTrue(probed["ok"], probed)
            self.assertEqual(probed["data"]["filename"], "OpenDL-main.zip")
            self.assertEqual(probed["data"]["size"], 4096)
            self.assertGreater(probed["data"]["free_disk_bytes"], 0)

            # Disk free endpoint returns free space & folder presets on loopback
            df_req = urllib.request.Request(
                f"{base}/api/disk_free",
                data=json.dumps({"path": td}).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer reveal-secret-tok"},
                method="POST",
            )
            with urlopen_safe(df_req, timeout=5) as r_df:
                df_res = json.loads(r_df.read().decode("utf-8"))
            self.assertTrue(df_res["ok"])
            self.assertGreater(df_res["free_disk_bytes"], 0)
            self.assertIsInstance(df_res["presets"], list)

            # Adding with paused=True queues job in paused status
            add_p_req = urllib.request.Request(
                f"{base}/api/add",
                data=json.dumps({"url": "https://example.com/paused.bin", "paused": True}).encode(),
                headers={"Content-Type": "application/json", "Authorization": "Bearer reveal-secret-tok"},
                method="POST",
            )
            with urlopen_safe(add_p_req, timeout=5) as r_ap:
                ap_res = json.loads(r_ap.read().decode("utf-8"))
            self.assertTrue(ap_res["ok"])
            self.assertEqual(ap_res["data"][0]["status"], "paused")

            # Refused when daemon allows remote access
            remote_srv = ThreadingHTTPServer(
                ("127.0.0.1", 0), _make_handler(mgr, "reveal-secret-tok", allow_remote=True)
            )
            threading.Thread(target=remote_srv.serve_forever, daemon=True).start()
            self.addCleanup(remote_srv.server_close)
            self.addCleanup(remote_srv.shutdown)
            r_req = urllib.request.Request(
                f"http://127.0.0.1:{remote_srv.server_address[1]}/api/token_reveal",
                data=b"{}",
                headers={"Content-Type": "application/json", "Authorization": "Bearer reveal-secret-tok"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_rem:
                urlopen_safe(r_req, timeout=5)
            self.assertEqual(ctx_rem.exception.code, 403)

    def test_job_meta_cookie_encrypted_at_rest_redacted_in_api_and_sent_on_download(self):
        import http.server
        import threading
        from opendl.core import DownloadManager
        from opendl.core.model import Status
        from opendl.web.daemon import _BadRequest, _sanitize_daemon_meta

        clean = _sanitize_daemon_meta(
            {"origin": "web", "cookie": "sid=BrowserSecretCookie99", "user_agent": "CustomBrowser/1.0"},
            {},
            allow_exec_hooks=False,
        )
        self.assertEqual(clean["cookie"], "sid=BrowserSecretCookie99")
        self.assertEqual(clean["user_agent"], "CustomBrowser/1.0")
        with self.assertRaises(_BadRequest):
            _sanitize_daemon_meta({"cookie": "a=1\r\nX-Bad: 1"}, {}, allow_exec_hooks=False)
        with self.assertRaises(_BadRequest):
            _sanitize_daemon_meta({"user_agent": "UA\nEvil"}, {}, allow_exec_hooks=False)

        seen_headers: list[dict[str, str]] = []

        class _CookieCheckHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                if self.headers.get("Cookie") != "sid=BrowserSecretCookie99":
                    self.send_response(403)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", "11")
                self.end_headers()

            def do_GET(self):
                seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                if self.headers.get("Cookie") != "sid=BrowserSecretCookie99":
                    self.send_response(403)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", "11")
                self.end_headers()
                self.wfile.write(b"cookie-data")

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CookieCheckHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db_path = os.path.join(td, "ck.db")
            mgr = DownloadManager(download_dir=td, db_path=db_path, auto_categorize=False)
            self.addCleanup(mgr.store.close)
            job = mgr.add(
                f"http://127.0.0.1:{port}/protected.bin",
                meta={"origin": "web", "cookie": "sid=BrowserSecretCookie99", "user_agent": "CustomBrowser/1.0"},
            )
            # Raw SQLite file must NOT contain plaintext cookie
            raw_db = Path(db_path).read_bytes()
            wal_p = Path(db_path + "-wal")
            if wal_p.exists():
                raw_db += wal_p.read_bytes()
            self.assertNotIn(b"BrowserSecretCookie99", raw_db)

            # Public DTO must redact raw cookie while indicating has_cookie=True
            dto = job.to_dict()
            self.assertNotIn("BrowserSecretCookie99", json.dumps(dto))
            self.assertTrue(dto["meta"].get("has_cookie"))

            # Worker sends Cookie and User-Agent headers and succeeds
            mgr.start()
            try:
                self.assertTrue(mgr.wait([job.id], timeout=15))
                done = mgr.get(job.id)
                self.assertEqual(done.status, Status.COMPLETED)
            finally:
                mgr.stop()
            self.assertTrue(any(h.get("cookie") == "sid=BrowserSecretCookie99" for h in seen_headers))
            self.assertTrue(any(h.get("user-agent") == "CustomBrowser/1.0" for h in seen_headers))

    def test_tui_local_web_prefers_canonical_port_and_exposes_token_modal(self):
        import socket
        from opendl.core import DownloadManager
        from opendl.tui.app import _TuiState, _settings_rows, _start_stop_local_web, handle_key
        from opendl.web import daemon as daemon_mod

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            mgr = DownloadManager(download_dir=td, db_path=os.path.join(td, "tui_port.db"), auto_categorize=False)
            self.addCleanup(mgr.store.close)
            state = _TuiState()
            # Use a free high port as mocked DEFAULT_DAEMON_PORT so test is deterministic even if 1700 is busy
            probe_s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe_s.bind(("127.0.0.1", 0))
            preferred_port = probe_s.getsockname()[1]
            probe_s.close()

            with mock.patch.object(daemon_mod, "DEFAULT_DAEMON_PORT", preferred_port):
                _start_stop_local_web(mgr, state)
                self.assertIsNotNone(state.web_server)
                try:
                    self.assertEqual(state.web_server.server_address[1], preferred_port)
                    self.assertEqual(state.web_url, f"http://127.0.0.1:{preferred_port}/")

                    # Starting a second TUI web server while preferred_port is busy falls back cleanly
                    state2 = _TuiState()
                    _start_stop_local_web(mgr, state2)
                    self.assertIsNotNone(state2.web_server)
                    try:
                        self.assertNotEqual(state2.web_server.server_address[1], preferred_port)
                    finally:
                        _start_stop_local_web(mgr, state2)

                    # Daemon Token & Extension row opens detail modal showing URL & token
                    rows = _settings_rows(mgr, state, mgr.get_config())
                    keys = {r["key"]: i for i, r in enumerate(rows)}
                    self.assertIn("daemon_token", keys)
                    state.view = "settings"
                    state.selected_idx = keys["daemon_token"]
                    handle_key(mgr, "\r", state)
                    self.assertIsNotNone(state.modal)
                    self.assertEqual(state.modal.action_id, "daemon_token")
                    self.assertEqual(state.modal.payload["url"], f"http://127.0.0.1:{preferred_port}/")
                    self.assertTrue(state.modal.payload["token"])
                finally:
                    _start_stop_local_web(mgr, state)

    def test_check_duplicate_endpoint_and_open_folder_by_path(self):
        import threading
        import urllib.request
        from opendl.core import DownloadManager
        from opendl.core.model import Job, Status
        from opendl.core.net import urlopen_safe
        from opendl.web.daemon import _ReuseThreadingHTTPServer, _make_handler

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            mgr = DownloadManager(download_dir=td, db_path=os.path.join(td, "dup.db"), auto_categorize=False)
            self.addCleanup(mgr.store.close)
            tok = "dup-check-secret-tok"
            srv = _ReuseThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, tok))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            port = srv.server_address[1]

            def post(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {tok}"},
                    method="POST",
                )
                with urlopen_safe(req, timeout=5) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            # 1) Clean file -> exists=False
            r0 = post("/api/check_duplicate", {"url": "https://example.com/a.zip", "dest_dir": td, "filename": "a.zip"})
            self.assertTrue(r0["ok"])
            self.assertFalse(r0["data"]["exists"])

            # 2) Existing file on disk (even without a job) -> kind=file_exists
            disk_file = Path(td) / "manual.zip"
            disk_file.write_bytes(b"hello-world")
            r1 = post("/api/check_duplicate", {"url": "https://example.com/other.zip", "dest_dir": td, "filename": "manual.zip"})
            self.assertTrue(r1["data"]["exists"])
            self.assertEqual(r1["data"]["kind"], "file_exists")
            self.assertEqual(r1["data"]["suggested_name"], "manual (1).zip")
            self.assertEqual(r1["data"]["existing_size"], 11)

            # 3) Completed job with file on disk -> kind=completed; changing filename clears warning
            done_file = Path(td) / "OpenDL-main.zip"
            done_file.write_bytes(b"zip-bytes-12345")
            j_done = Job(
                url="https://github.com/danielsolo707/OpenDL/archive/refs/heads/main.zip",
                filename="OpenDL-main.zip",
                dest=str(done_file),
                status=Status.COMPLETED,
                total=15,
                downloaded=15,
            )
            mgr.store.upsert_job(j_done)
            r2 = post("/api/check_duplicate", {"url": j_done.url, "dest_dir": td, "filename": "OpenDL-main.zip"})
            self.assertTrue(r2["data"]["exists"])
            self.assertEqual(r2["data"]["kind"], "completed")
            self.assertEqual(r2["data"]["job_id"], j_done.id)
            self.assertEqual(r2["data"]["suggested_name"], "OpenDL-main (1).zip")

            r2_renamed = post("/api/check_duplicate", {"url": j_done.url, "dest_dir": td, "filename": "OpenDL-v2.zip"})
            self.assertFalse(r2_renamed["data"]["exists"])

            # 4) Incomplete (paused) job -> kind=incomplete
            j_paused = Job(
                url="https://example.com/paused.iso",
                filename="paused.iso",
                dest=os.path.join(td, "paused.iso"),
                status=Status.PAUSED,
                total=1000,
                downloaded=400,
            )
            mgr.store.upsert_job(j_paused)
            r3 = post("/api/check_duplicate", {"url": j_paused.url, "dest_dir": td, "filename": "paused.iso"})
            self.assertTrue(r3["data"]["exists"])
            self.assertEqual(r3["data"]["kind"], "incomplete")
            self.assertEqual(r3["data"]["job_id"], j_paused.id)

            # 5) Active job -> kind=active
            j_active = Job(
                url="https://example.com/active.iso",
                filename="active.iso",
                dest=os.path.join(td, "active.iso"),
                status=Status.ACTIVE,
                total=1000,
                downloaded=250,
            )
            mgr.store.upsert_job(j_active)
            r4 = post("/api/check_duplicate", {"url": j_active.url, "dest_dir": td, "filename": "active.iso"})
            self.assertTrue(r4["data"]["exists"])
            self.assertEqual(r4["data"]["kind"], "active")
            self.assertEqual(r4["data"]["job_id"], j_active.id)

            # 6) /api/open_folder accepts raw path for file_exists reveal
            with mock.patch("opendl.web.daemon._open_path_in_file_manager", side_effect=lambda p: p) as mock_open:
                r5 = post("/api/open_folder", {"path": str(disk_file)})
                self.assertTrue(r5["ok"])
                self.assertEqual(os.path.abspath(r5["path"]), os.path.abspath(str(disk_file)))
                mock_open.assert_called_once()
