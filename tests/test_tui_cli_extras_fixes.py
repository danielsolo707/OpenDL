"""Regression tests for CLI, TUI, and Extras bug fixes."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout

from opendl import cli
from opendl.core import DownloadManager
from opendl.core.model import Job, Queue, Status
from opendl.extras import extract_archive, notify_webhook
from opendl.extras.integrations import DomainAuth, ssh_tunnel_command
from opendl.tui.app import _DUP_POLICIES, _TuiState, _handle_mouse_click, build_rich_renderable, handle_key

_HAS_RICH = importlib.util.find_spec("rich") is not None


try:
    import rich  # noqa: F401

    _HAS_RICH = True
except ImportError:
    _HAS_RICH = False


class TestCliTuiExtrasBugFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-step6-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "t.db")

    def test_cli_queue_add_accepts_human_speed_limit_2m_and_bare_queue_does_not_crash(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--db", self.db, "queue", "add", "nightly", "--concurrency", "2", "--speed-limit", "2M"])
        self.assertEqual(rc, 0)
        mgr = DownloadManager(download_dir=self.tmp, db_path=self.db)
        self.addCleanup(mgr.store.close)
        q = mgr.store.get_queue("nightly")
        self.assertIsNotNone(q)
        self.assertEqual(q.speed_limit, 2 * 1024 * 1024)

        # Bare `opendl queue` must not crash with AttributeError on args.json
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["--db", self.db, "queue"])
        self.assertEqual(rc2, 0)
        self.assertIn("nightly", buf2.getvalue())

    def test_cli_add_does_not_bake_global_speed_limit_into_job_and_config_redacts_proxy(self):
        mgr = DownloadManager(download_dir=self.tmp, db_path=self.db)
        mgr.update_config(speed_limit=123456, proxy_mode="custom", proxy_url="http://u:CliSecret99@proxy.example:8080")
        mgr.store.close()

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--db", self.db, "add", "https://example.com/a.bin", "--json"])
        self.assertEqual(rc, 0)
        items = json.loads(buf.getvalue())
        mgr2 = DownloadManager(download_dir=self.tmp, db_path=self.db)
        self.addCleanup(mgr2.store.close)
        j = mgr2.get(items[0]["id"])
        self.assertEqual(j.speed_limit, 0, "persisted global speed_limit was mistakenly baked into job.speed_limit")

        buf_cfg = io.StringIO()
        with redirect_stdout(buf_cfg):
            rc_cfg = cli.main(["--db", self.db, "config"])
        self.assertEqual(rc_cfg, 0)
        self.assertNotIn("CliSecret99", buf_cfg.getvalue())

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_tui_queue_toggle_preserves_hooks_and_visual_mode_bounds_and_rich_markup_escape(self):
        self.assertIn("error", _DUP_POLICIES)
        mgr = DownloadManager(download_dir=self.tmp, db_path=self.db)
        self.addCleanup(mgr.store.close)
        mgr.add_queue(Queue(name="nightly", concurrency=4, on_success="echo done", on_stop="echo stop"))
        mgr.store.upsert_job(Job(url="https://example.com/a[1].bin", filename="file[/red].bin", status=Status.FAILED, error="bad [/bold] err"))

        state = _TuiState()
        # Pressing `s` in queues view must preserve on_success/on_stop hooks!
        state.view = "queues"
        qs = mgr.list_queues()
        state.selected_idx = next(i for i, q in enumerate(qs) if q.name == "nightly")
        handle_key(mgr, "s", state)
        q_after = mgr.store.get_queue("nightly")
        self.assertEqual(q_after.on_success, "echo done")
        self.assertEqual(q_after.on_stop, "echo stop")

        # Visual `V` with out-of-range selected_idx must NOT raise IndexError!
        state.view = "downloads"
        state.selected_idx = 99
        handle_key(mgr, "V", state)

        # Right-click in queues view must NOT open downloads job_menu!
        state.view = "queues"
        state.modal = None
        state.hitboxes = [(5, 1, 80, ("row", 0))]
        _handle_mouse_click(mgr, state, 2, 10, 5)
        self.assertIsNone(state.modal)

    @unittest.skipUnless(_HAS_RICH, "rich not installed")
    def test_tui_rich_markup_escape_in_toast_and_queue_name(self):
        mgr = DownloadManager(download_dir=self.tmp, db_path=self.db)
        self.addCleanup(mgr.store.close)
        state = _TuiState()
        # Rich rendering with unescaped brackets in toast / queue name must NOT raise MarkupError!
        mgr.add_queue(Queue(name="q[/bold]name", concurrency=2))
        state.notify("error: [/cyan] unexpected [tag]")
        state.view = "queues"
        state.selected_idx = next(i for i, q in enumerate(mgr.list_queues()) if q.name == "q[/bold]name")
        from rich.console import Console
        import io as _io
        con = Console(file=_io.StringIO(), width=120, height=30, record=True)
        view = build_rich_renderable(mgr, state, term_width=120, term_height=30)
        con.print(view)

    def test_extract_archive_rejects_zip_symlink_and_notify_webhook_blocks_file_scheme(self):
        zpath = os.path.join(self.tmp, "sym.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            zi = zipfile.ZipInfo("link.txt")
            zi.create_system = 3  # Unix
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(zi, "/etc/passwd")
        with self.assertRaises(ValueError):
            extract_archive(zpath, os.path.join(self.tmp, "out"))

        self.assertFalse(notify_webhook("file:///etc/passwd", {"event": "test"}))

    def test_domain_auth_and_ssh_tunnel_hardening(self):
        a = DomainAuth()
        a.proxy = {"https": "http://p:8080", "*": "http://all:3128", "example.com": "http://d:8080"}
        env = a.proxy_env()
        self.assertIn("HTTPS_PROXY", env)
        self.assertNotIn("*_PROXY", env)
        self.assertNotIn("EXAMPLE.COM_PROXY", env)

        with self.assertRaises(ValueError):
            ssh_tunnel_command(18000, "-oProxyCommand=calc")


if __name__ == "__main__":
    unittest.main()
