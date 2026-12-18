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
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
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
        with tempfile.TemporaryDirectory() as td:
            artifact = Path(td) / "opendl.whl"
            artifact.write_bytes(b"wheel-bytes")
            sums = Path(td) / "SHA256SUMS"
            write_checksums([str(artifact)], str(sums))
            self.assertTrue(verify_checksums(str(sums))["ok"])
            artifact.write_bytes(b"tampered")
            self.assertFalse(verify_checksums(str(sums))["ok"])

    def test_telemetry_off_by_default_and_redacts_fields(self):
        with tempfile.TemporaryDirectory() as td:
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

    def test_extension_manifest_is_mv3_loopback_only(self):
        root = Path(__file__).resolve().parents[1]
        manifest = json.loads((root / "extension" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertIn("contextMenus", manifest["permissions"])
        self.assertTrue(all("127.0.0.1" in p or "localhost" in p for p in manifest["host_permissions"]))
        shared = (root / "extension" / "shared.js").read_text(encoding="utf-8")
        self.assertIn("only connects to a loopback", shared)
        self.assertIn("Authorization", shared)

    def test_cli_doctor_json_exit_code(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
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
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(DownloadError) as ctx:
                engine.download("magnet:?xt=urn:btih:" + "a" * 40, os.path.join(td, "x.iso"))
            self.assertIn("qBittorrent unavailable", str(ctx.exception))

    def test_concurrent_jobs_and_restart_recovery(self):
        from opendl.core import DownloadManager
        from opendl.core.model import Status
        from tests.rangeserver import start_server
        with tempfile.TemporaryDirectory() as td:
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
