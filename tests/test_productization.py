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
        expected_hosts = {"http://127.0.0.1/*", "http://localhost/*", "http://[::1]/*"}
        for browser, manifest in (("chrome", chrome), ("firefox", firefox)):
            self.assertEqual(manifest["manifest_version"], 3, browser)
            for perm in ("contextMenus", "storage", "activeTab", "downloads", "alarms"):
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
                        "style.css",
                        "popup.html",
                        "popup.js",
                        "options.html",
                        "options.js",
                        "icons/icon-16.png",
                        "icons/icon-48.png",
                        "icons/icon-128.png",
                    ):
                        self.assertIn(asset, names)
                    self.assertEqual(json.loads(zf.read("manifest.json")), manifest)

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
