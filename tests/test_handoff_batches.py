"""Comprehensive tests covering handoff Batches 1-4."""
from __future__ import annotations

import contextlib
import hashlib
import io
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from opendl import __version__
from opendl.cli import main as cli_main
from opendl.core import autostart, setup as setup_mod, uninstall as uninstall_mod, updates as updates_mod
from opendl.core.doctor import format_doctor, run_doctor
from opendl.core.errors import DownloadError, format_user_error, format_user_success
from opendl.core.manager import default_download_dir
from opendl.core.store import Store
from opendl.engine.http import HttpEngine, _select_steal_target, _verify_span_coverage
from opendl.web import daemon as daemon_mod


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_throttled_server(
    payload: bytes,
    *,
    per_conn_bps: int = 0,
    first_conn_bps: int = 0,
    drop_after_bytes: int = 0,
    drop_count: int = 0,
    supports_range: bool = True,
):
    state = {"reqs": 0, "drops_left": drop_count, "max_active": 0, "active": 0, "lock": threading.Lock()}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):  # noqa: A002
            return

        def _serve(self, head_only: bool) -> None:
            with state["lock"]:
                state["reqs"] += 1
                req_no = state["reqs"]
                state["active"] += 1
                if state["active"] > state["max_active"]:
                    state["max_active"] = state["active"]
            try:
                total = len(payload)
                rng = self.headers.get("Range")
                if supports_range and rng and rng.startswith("bytes="):
                    spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                    s_raw, _, e_raw = spec.partition("-")
                    start = int(s_raw) if s_raw else 0
                    end = int(e_raw) if e_raw else total - 1
                    end = min(end, total - 1)
                    if start >= total or start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    body = payload[start : end + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(body)))
                else:
                    body = payload
                    self.send_response(200)
                    if supports_range:
                        self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", '"test-etag-v1"')
                self.send_header("Connection", "close")
                self.end_headers()
                if head_only:
                    return
                bps = first_conn_bps if (first_conn_bps and req_no <= 2) else per_conn_bps
                chunk_sz = 16384
                sent = 0
                should_drop = False
                if drop_after_bytes > 0:
                    with state["lock"]:
                        if state["drops_left"] > 0:
                            state["drops_left"] -= 1
                            should_drop = True
                for off in range(0, len(body), chunk_sz):
                    piece = body[off : off + chunk_sz]
                    if should_drop and sent + len(piece) >= drop_after_bytes:
                        cut = max(1, drop_after_bytes - sent)
                        self.wfile.write(piece[:cut])
                        self.wfile.flush()
                        return
                    self.wfile.write(piece)
                    self.wfile.flush()
                    sent += len(piece)
                    if bps > 0:
                        time.sleep(len(piece) / float(bps))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return
            finally:
                with state["lock"]:
                    state["active"] -= 1

        def do_HEAD(self):  # noqa: N802
            self._serve(True)

        def do_GET(self):  # noqa: N802
            self._serve(False)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1], state


class TestBatch1CliErrorsAndPaths(unittest.TestCase):
    def test_format_helpers_include_what_why_next(self):
        err = format_user_error("Failed to connect.", "Daemon is off.", "Run `opendl server start`.")
        self.assertIn("Error: Failed to connect.", err)
        self.assertIn("Why: Daemon is off.", err)
        self.assertIn("Next step: Run `opendl server start`.", err)
        self.assertEqual(format_user_success("Done.", detail="File: /tmp/a.bin"), "Done. File: /tmp/a.bin")

    def test_unknown_command_gives_friendly_suggestion_not_raw_argparse(self):
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["setp"])
        self.assertEqual(ctx.exception.code, 2)
        out = err_buf.getvalue()
        self.assertIn("Error:", out)
        self.assertIn("Why:", out)
        self.assertIn("Next step:", out)
        self.assertIn("setup", out)
        self.assertNotIn("invalid choice:", out)

    def test_add_without_daemon_nontty_never_silent_queue(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "dl")
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td}, clear=False), \
                 mock.patch("sys.stdin.isatty", return_value=False), \
                 mock.patch("opendl.web.native_host._spawn_background_daemon") as spawn_mock, \
                 contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(["--db", db, "-o", dl, "add", "https://example.com/archive.zip"])
            self.assertEqual(rc, 0)
            spawn_mock.assert_not_called()
            self.assertIn("Destination:", out_buf.getvalue())
            self.assertIn("NOT started yet", err_buf.getvalue())
            self.assertIn("opendl wait", err_buf.getvalue())

    def test_wait_reports_success_and_failure_never_silent(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "dl")
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td}, clear=False), \
                 contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(["--db", db, "-o", dl, "wait"])
            self.assertEqual(rc, 0)
            self.assertIn("Done. All waited downloads completed.", out_buf.getvalue())

            out_buf, err_buf = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td}, clear=False), \
                 contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(["--db", db, "-o", dl, "wait", "no-such-job-id"])
            self.assertEqual(rc, 1)
            self.assertIn("Error: Wait finished", err_buf.getvalue())
            self.assertIn("Next step:", err_buf.getvalue())

    def test_add_without_daemon_tty_autostarts_transparently(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "dl")
            out_buf, err_buf = io.StringIO(), io.StringIO()
            fake_live = {"url": "http://127.0.0.1:1700", "pid": 4242, "port": 1700}
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td, "CI": ""}, clear=False), \
                 mock.patch("sys.stdin.isatty", return_value=True), \
                 mock.patch("opendl.web.daemon.discover_running_daemon", side_effect=[None, fake_live]), \
                 mock.patch("opendl.web.native_host._spawn_background_daemon") as spawn_mock, \
                 contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli_main(["--db", db, "-o", dl, "add", "https://example.com/file.bin"])
            self.assertEqual(rc, 0)
            spawn_mock.assert_called_once()
            self.assertIn("Started OpenDL background daemon", out_buf.getvalue())
            self.assertIn("opendl server stop", out_buf.getvalue())

    def test_daemon_web_always_prints_dashboard_url_when_browser_opens(self):
        from opendl.core.manager import DownloadManager

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "dl")
            mgr = DownloadManager(download_dir=dl, db_path=db)
            port = _free_port()
            out_buf = io.StringIO()
            try:
                def _stop_later():
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if daemon_mod.discover_running_daemon(db):
                            break
                        time.sleep(0.05)
                    live = daemon_mod.discover_running_daemon(db)
                    if live:
                        from opendl.web.remote import RemoteMgr
                        RemoteMgr(live["url"], token=live.get("token"))._post("/api/stop", {})

                stopper = threading.Thread(target=_stop_later, daemon=True)
                stopper.start()
                with mock.patch("webbrowser.open", return_value=True), contextlib.redirect_stdout(out_buf):
                    daemon_mod.serve(mgr, host="127.0.0.1", port=port, open_browser=True)
                stopper.join(timeout=5)
            finally:
                mgr.store.close()
            stdout = out_buf.getvalue()
            self.assertIn(f"Dashboard: http://127.0.0.1:{port}/", stdout)
            self.assertIn(f"Downloads: {os.path.abspath(dl)}", stdout)
            self.assertTrue(os.path.isfile(daemon_mod.daemon_log_path(db)))
            tail = daemon_mod.read_daemon_log_tail(db, max_lines=5)
            self.assertTrue(any("started" in ln for ln in tail))

    def test_default_download_dir_env_and_xdg_and_doctor_no_db_create(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            custom_dl = os.path.join(td, "CustomDownloads")
            os.makedirs(custom_dl)
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_DOWNLOAD_DIR": custom_dl}, clear=False):
                self.assertEqual(default_download_dir(), os.path.abspath(custom_dl))
                report = run_doctor(db_path=os.path.join(td, "nonexistent.db"))
                self.assertFalse(os.path.exists(os.path.join(td, "nonexistent.db")))
                names = {c["name"] for c in report["checks"]}
                for expected in ("download_dir", "daemon", "daemon_log", "autostart", "browser_integration", "setup_preferences", "updates"):
                    self.assertIn(expected, names)
                self.assertIn("OpenDL doctor", format_doctor(report))


class TestBatch2SetupAndAutostart(unittest.TestCase):
    def test_setup_yes_persists_choices_without_silent_install(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "Downloads")
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_DOWNLOAD_DIR": dl}, clear=False):
                res = setup_mod.run_setup(
                    db_path=db,
                    state_dir=td,
                    assume_yes=True,
                    skip_browser_register=True,
                    autostart_disable_fn=lambda **kw: {"ok": True, "removed": []},
                )
            self.assertTrue(res["ok"])
            self.assertFalse(res["autostart_enabled"])
            self.assertEqual(res["update_policy"], "notify")
            self.assertEqual(res["download_dir"], os.path.abspath(dl))
            self.assertIn("opendl-mcp", res["mcp_config"])
            st = Store(db)
            try:
                self.assertEqual(st.get_setting("update_policy"), "notify")
                self.assertEqual(st.get_setting("autostart_enabled"), False)
                self.assertEqual(st.get_setting("setup_version"), __version__)
            finally:
                st.close()

    def test_setup_interactive_four_enters_accepts_defaults(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "DL")
            install_called = []
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_DOWNLOAD_DIR": dl}, clear=False):
                res = setup_mod.run_setup(
                    db_path=db,
                    state_dir=td,
                    assume_yes=False,
                    tty_override=True,
                    input_fn=lambda _p: "",
                    printer=lambda _m: None,
                    skip_browser_register=True,
                    install_fn=lambda: (install_called.append(True) or {"ok": True}),
                    autostart_disable_fn=lambda **kw: {"ok": True, "removed": []},
                )
            self.assertTrue(res["ok"])
            self.assertEqual(res["download_dir"], os.path.abspath(dl))
            self.assertEqual(res["update_policy"], "notify")
            self.assertFalse(res["autostart_enabled"])

    def test_setup_declining_extras_reports_skipped_not_installed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            db = os.path.join(td, "opendl.db")
            dl = os.path.join(td, "DL")
            answers = iter(["", "n", "", ""])
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td, "OPENDL_DOWNLOAD_DIR": dl}, clear=False):
                with mock.patch.object(setup_mod, "missing_optional_extras", return_value=["mcp"]):
                    res = setup_mod.run_setup(
                        db_path=db,
                        state_dir=td,
                        assume_yes=False,
                        tty_override=True,
                        input_fn=lambda _p: next(answers),
                        printer=lambda _m: None,
                        skip_browser_register=True,
                        install_fn=lambda: self.fail("installer must not run when extras are declined"),
                        autostart_disable_fn=lambda **kw: {"ok": True, "removed": []},
                    )
            self.assertTrue(res["ok"])
            self.assertTrue(res["extras"]["skipped"])
            self.assertTrue(res["extras"]["declined"])
            self.assertIn("chose not to install", res["extras"]["reason"])
            self.assertTrue(res["extras"]["next_step"])

    def test_install_extras_guards_frozen_pipx_and_pep668(self):
        frozen = {"method": "frozen", "can_pip_install": False, "pep668": False, "install_cmd": 'pipx install "opendl-cli[all]"'}
        res_f = setup_mod.install_extras(env=frozen)
        self.assertFalse(res_f["ok"])
        self.assertTrue(res_f["skipped"])
        pipx = {"method": "pipx", "can_pip_install": False, "pep668": False, "install_cmd": 'pipx install --force "opendl-cli[all]"'}
        res_p = setup_mod.install_extras(env=pipx)
        self.assertIn("pipx", res_p["reason"])
        pep = {"method": "system", "can_pip_install": False, "pep668": True, "install_cmd": 'pipx install "opendl-cli[all]"'}
        res_e = setup_mod.install_extras(env=pep)
        self.assertIn("PEP 668", res_e["reason"])

    def test_autostart_templates_loopback_only_and_no_secrets(self):
        cmd = ["pythonw.exe", "-m", "opendl", "server", "start", "--host", "127.0.0.1", "--port", "1700"]
        sd = autostart._render_systemd_unit(cmd, "/tmp/opendl/daemon.log")
        self.assertIn("Restart=on-failure", sd)
        self.assertNotIn("TOKEN", sd.upper().replace("OPENDL_NO_BROWSER", ""))
        pl = autostart._render_launchd_plist(cmd, "/tmp/opendl/daemon.log")
        self.assertIn("RunAtLoad", pl)
        self.assertIn("com.opendl.daemon", pl)
        xml = autostart._render_windows_task_xml(cmd)
        self.assertIn("<LogonTrigger>", xml)
        self.assertIn("<RestartOnFailure>", xml)
        self.assertIn("<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>", xml)
        with self.assertRaises(ValueError):
            autostart._daemon_command(host="0.0.0.0", port=1700)


class TestBatch3SegmentationAndWorkStealing(unittest.TestCase):
    def test_select_steal_target_prefers_slow_high_eta_span(self):
        spans = [
            [0, 100_000, 499_999],       # rem = 400k @ 20 KB/s => ETA = 20s (SLOW)
            [500_000, 100_000, 1_199_999],  # rem = 600k @ 2 MB/s => ETA = 0.3s (FAST)
        ]
        target = _select_steal_target(
            spans,
            [True, True],
            [20_000.0, 2_000_000.0],
            [0.1, 0.1],
            [20_000, 600_000],
            min_split=65_536,
            now_ts=1.1,
        )
        self.assertEqual(target, 0)

    def test_verify_span_coverage_catches_gap_overlap_and_incomplete(self):
        _verify_span_coverage([[0, 50, 49], [50, 50, 99]], 100)
        with self.assertRaises(DownloadError):
            _verify_span_coverage([[0, 50, 49], [51, 49, 99]], 100)  # gap at 50
        with self.assertRaises(DownloadError):
            _verify_span_coverage([[0, 49, 49], [50, 50, 99]], 100)  # incomplete
        with self.assertRaises(DownloadError):
            _verify_span_coverage([[0, 60, 59], [50, 50, 99]], 100)  # overlap

    def test_throttled_multi_conn_faster_and_checksum_verified(self):
        payload = os.urandom(512 * 1024)
        expected_sha = hashlib.sha256(payload).hexdigest()
        srv, port, _state = _start_throttled_server(payload, per_conn_bps=220_000, supports_range=True)
        try:
            url = f"http://127.0.0.1:{port}/blob.bin"
            eng = HttpEngine()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                p1 = os.path.join(td, "one.bin")
                t0 = time.monotonic()
                eng.download(url, p1, connections=1, checksum=expected_sha, timeout=20)
                t_one = time.monotonic() - t0

                p4 = os.path.join(td, "four.bin")
                t1 = time.monotonic()
                eng.download(url, p4, connections=4, checksum=expected_sha, timeout=20)
                t_four = time.monotonic() - t1

                self.assertEqual(hashlib.sha256(Path(p1).read_bytes()).hexdigest(), expected_sha)
                self.assertEqual(hashlib.sha256(Path(p4).read_bytes()).hexdigest(), expected_sha)
                # Multi-segment must beat single-stream meaningfully on a throttled-per-conn server.
                self.assertLess(t_four, t_one * 0.75, f"expected speedup: 4-conn={t_four:.2f}s vs 1-conn={t_one:.2f}s")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_drop_resume_and_single_conn_fallback_checksum_verified(self):
        payload = os.urandom(384 * 1024)
        expected_sha = hashlib.sha256(payload).hexdigest()
        srv_drop, port_drop, _ = _start_throttled_server(
            payload, per_conn_bps=0, drop_after_bytes=120_000, drop_count=2, supports_range=True
        )
        srv_single, port_single, _ = _start_throttled_server(payload, supports_range=False)
        try:
            eng = HttpEngine()
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                dest_drop = os.path.join(td, "drop.bin")
                eng.download(f"http://127.0.0.1:{port_drop}/drop.bin", dest_drop, connections=4, retries=5, checksum=expected_sha, timeout=15)
                self.assertEqual(hashlib.sha256(Path(dest_drop).read_bytes()).hexdigest(), expected_sha)

                dest_single = os.path.join(td, "single.bin")
                eng.download(f"http://127.0.0.1:{port_single}/single.bin", dest_single, connections=4, retries=2, checksum=expected_sha, timeout=15)
                self.assertEqual(hashlib.sha256(Path(dest_single).read_bytes()).hexdigest(), expected_sha)
        finally:
            srv_drop.shutdown()
            srv_drop.server_close()
            srv_single.shutdown()
            srv_single.server_close()


class TestBatch4UpdatesUninstallAndPyPI(unittest.TestCase):
    def test_update_handles_github_prereleases_list(self):
        payload = [
            {"tag_name": "v0.1.0", "prerelease": True, "draft": False, "html_url": "https://example/010"},
            {"tag_name": "v9.9.9", "prerelease": True, "draft": False, "html_url": "https://example/999"},
            {"tag_name": "v10.0.0", "prerelease": False, "draft": True, "html_url": "https://example/draft"},
        ]
        with mock.patch("opendl.core.updates._fetch_json", return_value=payload):
            res = updates_mod.check_for_update(url="https://api.github.com/repos/x/y/releases")
        self.assertTrue(res["update_available"])
        self.assertEqual(res["latest"], "9.9.9")
        self.assertIsNone(res["error"])

    def test_update_disabled_env_and_active_download_guard(self):
        with mock.patch.dict(os.environ, {"OPENDL_NO_UPDATE_CHECK": "1"}, clear=False):
            res = updates_mod.check_for_update()
        self.assertEqual(res["source"], "disabled")
        self.assertFalse(res["update_available"])

        venv_env = {"method": "venv", "can_pip_install": True, "upgrade_cmd": "pip install -U opendl-cli"}
        res_def = updates_mod.apply_update(env=venv_env, active_downloads_count=2)
        self.assertFalse(res_def["ok"])
        self.assertTrue(res_def["deferred"])
        self.assertIn("active", res_def["error"])

    def test_update_rolls_back_on_failed_post_check(self):
        venv_env = {"method": "venv", "can_pip_install": True, "upgrade_cmd": "pip install -U opendl-cli"}
        cmds = []

        def fake_run(cmd, timeout=300.0):
            cmds.append(cmd)
            class _P:
                returncode = 0
                stdout = ""
                stderr = ""
            return _P()

        with mock.patch("opendl.core.updates._run_upgrade_cmd", side_effect=fake_run), \
             mock.patch("opendl.core.updates._installed_version_check", return_value=None):
            res = updates_mod.apply_update(env=venv_env, active_downloads_count=0)
        self.assertFalse(res["ok"])
        self.assertTrue(res["rolled_back"])
        self.assertEqual(len(cmds), 2)
        self.assertIn(f"opendl-cli=={__version__}", cmds[1])

    def test_uninstall_dry_run_and_nontty_purge_refusal(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            err_buf = io.StringIO()
            with mock.patch.dict(os.environ, {"OPENDL_STATE_DIR": td}, clear=False), \
                 mock.patch("sys.stdin.isatty", return_value=False), \
                 contextlib.redirect_stderr(err_buf):
                rc = cli_main(["--db", os.path.join(td, "opendl.db"), "uninstall", "--purge-state"])
            self.assertEqual(rc, 2)
            self.assertIn("Refusing to delete state directory", err_buf.getvalue())
            self.assertTrue(os.path.isdir(td))

            res = uninstall_mod.run_uninstall(db_path=os.path.join(td, "opendl.db"), state_dir=td, purge_state=True, dry_run=True)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertTrue(os.path.isdir(td))

    def test_pypi_metadata_and_absolute_readme_images(self):
        root = Path(__file__).resolve().parents[1]
        pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        try:
            import tomllib  # type: ignore[import-not-found]
            data = tomllib.loads(pyproject_text)
            self.assertEqual(data["project"]["authors"][0]["name"], "Daniel Soleimani")
            self.assertIn("mcp", data["project"]["description"].lower())
        except ModuleNotFoundError:
            # Python 3.10 stdlib has no tomllib.
            self.assertRegex(pyproject_text, r'authors\s*=\s*\[\s*\{\s*name\s*=\s*"Daniel Soleimani"\s*\}\s*\]')
            m = re.search(r'^description\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
            self.assertIsNotNone(m)
            assert m is not None
            self.assertIn("mcp", m.group(1).lower())
        readme = (root / "README.md").read_text(encoding="utf-8")
        imgs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme)
        self.assertGreaterEqual(len(imgs), 4)
        for img_url in imgs:
            self.assertTrue(
                img_url.startswith("https://"),
                f"README image must use absolute HTTPS URL for PyPI: {img_url}",
            )
            self.assertNotIn("docs/screenshots/", img_url.split("raw.githubusercontent.com")[0])
        for asset in ("architecture.svg", "webui-downloads-dark.png", "tui-control-center.svg", "tui-queues.svg"):
            self.assertIn(
                f"https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/{asset}",
                readme,
            )


if __name__ == "__main__":
    unittest.main()
