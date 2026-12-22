"""Comprehensive tests for Phase 1-3 TUI Control Center, persisted settings, CLI batch/seq, and APIs."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer

from opendl import cli
from opendl.core import DownloadManager
from opendl.web.daemon import _make_handler
from opendl.core.model import Queue, Schedule, Status
from opendl.core.net import parse_bytes, urlopen_safe
from opendl.web.remote import RemoteMgr
from opendl.tui import (
    _TuiState,
    _parse_ansi_csi,
    _settings_rows,
    build_rich_renderable,
    handle_key,
)
from opendl.tui.modals import FormField, ModalState, handle_modal_key, render_modal_rich
from tests.rangeserver import start_server

try:
    import rich  # noqa: F401

    _HAS_RICH = True
except ImportError:
    _HAS_RICH = False


def _type_str(mgr, state, text: str) -> None:
    for ch in text:
        handle_key(mgr, ch, state)


def _render_text(renderable, width: int = 90, height: int = 24) -> str:
    from rich.console import Console

    buf = io.StringIO()
    con = Console(file=buf, width=width, height=height, force_terminal=False, color_system=None)
    con.print(renderable)
    return buf.getvalue()


def _close_mgr(mgr: DownloadManager) -> None:
    try:
        mgr.stop()
    finally:
        try:
            mgr.store.close()
        except Exception:
            pass


class _TempMixin:
    def mktempdir(self) -> str:
        td = tempfile.mkdtemp(prefix="opendl-tui-test-")
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        return td


class TestPhase1CoreAndApi(_TempMixin, unittest.TestCase):
    def test_parse_bytes_variants(self):
        self.assertEqual(parse_bytes(0), 0)
        self.assertEqual(parse_bytes("0"), 0)
        self.assertEqual(parse_bytes(""), 0)
        self.assertEqual(parse_bytes("unlimited"), 0)
        self.assertEqual(parse_bytes("1024"), 1024)
        self.assertEqual(parse_bytes("500K"), 512000)
        self.assertEqual(parse_bytes("2.5M"), int(2.5 * 1024 * 1024))
        self.assertEqual(parse_bytes("1G"), 1024 ** 3)
        with self.assertRaises(ValueError):
            parse_bytes(-5)
        with self.assertRaises(ValueError):
            parse_bytes("not-a-size")

    def test_settings_persistence_across_restart(self):
        td = self.mktempdir()
        db = os.path.join(td, "opendl.db")
        dl = os.path.join(td, "dl")
        os.makedirs(dl, exist_ok=True)

        m1 = DownloadManager(download_dir=dl, db_path=db)
        self.addCleanup(_close_mgr, m1)
        cfg = m1.update_config(
            max_concurrent=1,
            default_connections=6,
            backend="urllib",
            speed_limit=parse_bytes("500K"),
            auto_categorize=False,
            tui_theme="cyan",
        )
        self.assertEqual(cfg["max_concurrent"], 1)
        self.assertEqual(cfg["default_connections"], 6)
        self.assertEqual(cfg["backend"], "urllib")
        self.assertEqual(cfg["speed_limit"], 512000)
        self.assertFalse(cfg["auto_categorize"])
        self.assertEqual(cfg["tui_theme"], "cyan")

        m1.set_domain_limit("example.com", parse_bytes("250K"))
        m1.set_domain_auth("priv.example", username="alice", password="secret", cookie="sid=1", insecure_tls=True)
        _close_mgr(m1)

        # Re-open with None defaults so persisted SQLite settings are loaded
        m2 = DownloadManager(download_dir=dl, db_path=db)
        self.addCleanup(_close_mgr, m2)
        cfg2 = m2.get_config()
        self.assertEqual(cfg2["max_concurrent"], 1)
        self.assertEqual(cfg2["default_connections"], 6)
        self.assertEqual(cfg2["backend"], "urllib")
        self.assertEqual(cfg2["speed_limit"], 512000)
        self.assertFalse(cfg2["auto_categorize"])
        self.assertEqual(cfg2["tui_theme"], "cyan")
        self.assertEqual(cfg2["domain_limits"].get("example.com"), 256000)
        self.assertEqual(cfg2["domain_auth"]["priv.example"]["username"], "alice")
        self.assertTrue(cfg2["domain_auth"]["priv.example"]["insecure_tls"])

        m2.set_domain_limit("example.com", 0)
        m2.set_domain_auth("priv.example", remove=True)
        cfg3 = m2.get_config()
        self.assertNotIn("example.com", cfg3["domain_limits"])
        self.assertNotIn("priv.example", cfg3["domain_auth"])

    def test_update_job_remove_queue_toggle_schedule_purge_and_checksum(self):
        td = self.mktempdir()
        srv_root = os.path.join(td, "srv")
        dl = os.path.join(td, "dl")
        os.makedirs(srv_root, exist_ok=True)
        os.makedirs(dl, exist_ok=True)
        payload = b"opendl-checksum-payload-" * 64
        expected_sha = hashlib.sha256(payload).hexdigest()
        with open(os.path.join(srv_root, "sample.bin"), "wb") as fp:
            fp.write(payload)
        httpd, port = start_server(srv_root)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(td, "opendl.db"))
        self.addCleanup(_close_mgr, mgr)
        mgr.start()
        mgr.add_queue(Queue("custom", concurrency=1, priority=2, speed_limit=100000))
        j = mgr.add(
            f"http://127.0.0.1:{port}/sample.bin",
            queue="custom",
            checksum=expected_sha,
            checksum_type="sha256",
        )
        mgr.wait([j.id], timeout=15)
        j = mgr.get(j.id)
        self.assertEqual(j.status, Status.COMPLETED)

        res = mgr.verify_job_checksum(j.id)
        self.assertTrue(res["ok"])
        self.assertTrue(res["matched"])
        self.assertEqual(res["checksum"], expected_sha)

        j2 = mgr.add(f"http://127.0.0.1:{port}/sample.bin", queue="custom")
        mgr.pause(j2.id)
        self.assertTrue(mgr.update_job(j2.id, priority=9, connections=8, speed_limit=65536, category="archives"))
        j2_after = mgr.get(j2.id)
        self.assertEqual(j2_after.priority, 9)
        self.assertEqual(j2_after.connections, 8)
        self.assertEqual(j2_after.speed_limit, 65536)
        self.assertEqual(j2_after.category, "archives")

        self.assertFalse(mgr.remove_queue("default"))
        self.assertTrue(mgr.remove_queue("custom"))
        self.assertEqual(mgr.get(j2.id).queue, "default")

        sid = mgr.add_schedule(Schedule(kind="daily", at="02:30", url=f"http://127.0.0.1:{port}/sample.bin")).id
        self.assertFalse(mgr.toggle_schedule(sid))
        self.assertTrue(mgr.toggle_schedule(sid))

        # Purge completed records only (keep file)
        removed = mgr.purge_completed(remove_files=False)
        self.assertEqual(removed, 1)
        self.assertIsNone(mgr.get(j.id))
        self.assertTrue(os.path.exists(j.dest))

    def test_daemon_and_remote_new_endpoints(self):
        td = self.mktempdir()
        dl = os.path.join(td, "dl")
        os.makedirs(dl, exist_ok=True)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(td, "opendl.db"))
        self.addCleanup(_close_mgr, mgr)
        ds = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, "tok123"))
        t = threading.Thread(target=ds.serve_forever, daemon=True)
        t.start()
        self.addCleanup(ds.server_close)
        self.addCleanup(ds.shutdown)

        rm = RemoteMgr(f"http://127.0.0.1:{ds.server_address[1]}", token="tok123")
        cfg = rm.update_config(max_concurrent=2, default_connections=6, speed_limit=204800, tui_theme="emerald")
        self.assertEqual(cfg["max_concurrent"], 2)
        self.assertEqual(cfg["speed_limit"], 204800)
        self.assertEqual(cfg["tui_theme"], "emerald")

        rm.add_queue(Queue("nightly", concurrency=1, priority=5, speed_limit=51200))
        qnames = [q["name"] for q in rm.list_queues()]
        self.assertIn("nightly", qnames)

        j = rm.add("https://example.com/file.iso", queue="nightly")
        self.assertTrue(rm.update_job(j.id, priority=11, speed_limit=32768))
        self.assertEqual(rm.get(j.id).priority, 11)
        self.assertEqual(rm.get(j.id).speed_limit, 32768)

        self.assertTrue(rm.remove_queue("nightly"))
        self.assertEqual(rm.get(j.id).queue, "default")

        sched = Schedule(kind="daily", at="04:00", target="default")
        rm.add_schedule(sched)
        sid = rm.list_schedules()[0]["id"]
        self.assertFalse(rm.toggle_schedule(sid, False))
        self.assertTrue(rm.toggle_schedule(sid, True))

        dl_res = rm.set_domain_limit("cdn.example", 131072)
        self.assertEqual(dl_res.get("cdn.example"), 131072)
        da_res = rm.set_domain_auth("cdn.example", username="u1", password="p1")
        self.assertEqual(da_res["cdn.example"]["username"], "u1")

        rm.cancel(j.id)
        self.assertEqual(rm.purge_completed(remove_files=False), 1)
        self.assertIsNone(rm.get(j.id))

    def test_cli_sequential_batch_and_human_limits(self):
        td = self.mktempdir()
        srv_root = os.path.join(td, "srv")
        dl = os.path.join(td, "dl")
        dl2 = os.path.join(td, "dl2")
        os.makedirs(srv_root, exist_ok=True)
        os.makedirs(dl, exist_ok=True)
        os.makedirs(dl2, exist_ok=True)
        with open(os.path.join(srv_root, "f1.bin"), "wb") as fp:
            fp.write(b"alpha" * 512)
        with open(os.path.join(srv_root, "f2.bin"), "wb") as fp:
            fp.write(b"bravo" * 512)
        httpd, port = start_server(srv_root)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        batch_txt = os.path.join(td, "batch.txt")
        with open(batch_txt, "w", encoding="utf-8") as fp:
            fp.write("# comment line\n")
            fp.write(f"http://127.0.0.1:{port}/f1.bin\n")
            fp.write(f"http://127.0.0.1:{port}/f2.bin\n")

        db = os.path.join(td, "cli.db")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["--db", db, "-o", dl, "add", "--batch", batch_txt, "--sequential", "--wait"])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(dl, "other", "f1.bin")) or os.path.exists(os.path.join(dl, "f1.bin")))

        mgr = DownloadManager(download_dir=dl, db_path=db)
        self.addCleanup(_close_mgr, mgr)
        jobs = mgr.list()
        self.assertEqual(len(jobs), 2)
        self.assertTrue(all(j.status == Status.COMPLETED for j in jobs))
        self.assertEqual(mgr.max_concurrent, 1)
        _close_mgr(mgr)

        # Human limit via CLI
        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli.main(["--db", db, "limit", jobs[0].id, "500K"])
        self.assertEqual(rc2, 0)

        # fetch --batch
        db2 = os.path.join(td, "cli2.db")
        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc3 = cli.main(["--db", db2, "-o", dl2, "--no-categorize", "fetch", "--batch", batch_txt])
        self.assertEqual(rc3, 0)
        self.assertTrue(os.path.exists(os.path.join(dl2, "f1.bin")))
        self.assertTrue(os.path.exists(os.path.join(dl2, "f2.bin")))


class TestTuiControlCenter(_TempMixin, unittest.TestCase):
    def _mk_mgr(self):
        td = self.mktempdir()
        dl = os.path.join(td, "dl")
        os.makedirs(dl, exist_ok=True)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(td, "opendl.db"))
        self.addCleanup(_close_mgr, mgr)
        return td, dl, mgr

    def test_action_menu_and_sequential_toggle(self):
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        handle_key(mgr, "m", state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.kind, "menu_overlay")
        self.assertEqual(state.modal.payload["tab"], "actions")
        # Live search for "sequential" and run with Enter
        _type_str(mgr, state, "sequential")
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(mgr.max_concurrent, 1)

        # F2 opens menu again; first Esc clears query, second Esc closes cleanly
        handle_key(mgr, "F2", state)
        self.assertEqual(state.modal.kind, "menu_overlay")
        _type_str(mgr, state, "xyz_none")
        handle_key(mgr, "\x1b", state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.payload["query"], "")
        handle_key(mgr, "\x1b", state)
        self.assertIsNone(state.modal)

        # F1 / ? opens Menu on the Help tab, and ? closes it
        handle_key(mgr, "F1", state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.kind, "menu_overlay")
        self.assertEqual(state.modal.payload["tab"], "help")
        handle_key(mgr, "?", state)
        self.assertIsNone(state.modal)

    def test_add_modal_urls_batch_and_sequential(self):
        td, _, mgr = self._mk_mgr()
        state = _TuiState()
        handle_key(mgr, "a", state)
        self.assertEqual(state.modal.action_id, "submit_add")

        # Type two URLs into field 0, move to field 2 (sequential toggle), press Space, submit
        _type_str(mgr, state, "https://example.com/a.zip https://example.com/b.zip")
        handle_key(mgr, "DOWN", state)  # batch_file
        handle_key(mgr, "DOWN", state)  # sequential
        handle_key(mgr, " ", state)     # toggle ON
        handle_key(mgr, "\r", state)    # submit
        self.assertIsNone(state.modal)
        self.assertEqual(len(mgr.list()), 2)
        self.assertEqual(mgr.max_concurrent, 1)

        # Batch file inside Add modal
        bf = os.path.join(td, "urls.txt")
        with open(bf, "w", encoding="utf-8") as fp:
            fp.write("https://example.com/c.zip\nhttps://example.com/d.zip\n")
        handle_key(mgr, "a", state)
        handle_key(mgr, "DOWN", state)  # batch_file field
        _type_str(mgr, state, bf)
        handle_key(mgr, "\r", state)
        self.assertEqual(len(mgr.list()), 4)

    def test_edit_job_detail_checksum_and_delete_modals(self):
        td, dl, mgr = self._mk_mgr()
        fpath = os.path.join(dl, "doc.bin")
        with open(fpath, "wb") as fp:
            fp.write(b"verify-me")
        j = mgr.add("https://example.com/doc.bin")
        j.dest = fpath
        j.status = Status.COMPLETED
        mgr.store.upsert_job(j)

        state = _TuiState()
        # Edit modal ('e')
        handle_key(mgr, "e", state)
        self.assertEqual(state.modal.action_id, "submit_edit_job")
        handle_key(mgr, "DOWN", state)  # queue
        handle_key(mgr, "DOWN", state)  # priority
        handle_key(mgr, "\x15", state)  # Ctrl+U clear
        _type_str(mgr, state, "7")
        handle_key(mgr, "DOWN", state)  # connections
        handle_key(mgr, "DOWN", state)  # speed_limit
        handle_key(mgr, "\x15", state)
        _type_str(mgr, state, "256K")
        handle_key(mgr, "\r", state)
        self.assertEqual(mgr.get(j.id).priority, 7)
        self.assertEqual(mgr.get(j.id).speed_limit, 262144)

        # Enter focuses the Inspector instead of stacking a duplicate modal on top of it
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(state.focus, "inspector")

        # Verify Hash writes its result into the panel state (still no modal)
        from opendl.tui.app import _execute_command

        _execute_command(mgr, state, "verify_checksum", {})
        self.assertIsNone(state.modal)
        self.assertTrue(state.checksum_results[j.id]["ok"])
        self.assertEqual(state.focus, "inspector")
        handle_key(mgr, "\x1b", state)

        # Delete Keep File(s) ('d' -> Enter)
        handle_key(mgr, "d", state)
        self.assertEqual(state.modal.action_id, "confirm_delete")
        handle_key(mgr, "\r", state)  # Keep File(s)
        self.assertIsNone(mgr.get(j.id))
        self.assertTrue(os.path.exists(fpath))

        # Delete Purge File(s) ('d' -> DOWN -> Enter)
        fpath2 = os.path.join(dl, "doc2.bin")
        with open(fpath2, "wb") as fp:
            fp.write(b"erase-me")
        j2 = mgr.add("https://example.com/doc2.bin")
        j2.dest = fpath2
        mgr.store.upsert_job(j2)
        state.selected_idx = 0
        handle_key(mgr, "d", state)
        handle_key(mgr, "DOWN", state)  # Purge File(s)
        handle_key(mgr, "\r", state)
        self.assertIsNone(mgr.get(j2.id))
        self.assertFalse(os.path.exists(fpath2))

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_multiselect_sort_filter_and_viewport_scroll(self):
        _, _, mgr = self._mk_mgr()
        for i in range(25):
            mgr.add(f"https://example.com/file_{i:02d}.bin")

        state = _TuiState()
        ren_top = build_rich_renderable(mgr, state, term_width=90, term_height=18)
        txt_top = _render_text(ren_top, width=90, height=18)
        self.assertEqual(state.scroll_offset, 0)
        self.assertIn("file_", txt_top)

        handle_key(mgr, "END", state)
        build_rich_renderable(mgr, state, term_width=90, term_height=18)
        self.assertGreater(state.scroll_offset, 0)

        handle_key(mgr, "HOME", state)
        handle_key(mgr, "PGDN", state)
        self.assertEqual(state.selected_idx, 10)
        handle_key(mgr, "PGUP", state)
        self.assertEqual(state.selected_idx, 0)

        # Multi-select 'v' and 'A'
        handle_key(mgr, "v", state)
        self.assertEqual(len(state.marked), 1)
        handle_key(mgr, "A", state)
        self.assertEqual(len(state.marked), 25)
        handle_key(mgr, "A", state)
        self.assertEqual(len(state.marked), 0)

        # Sort & Filter
        handle_key(mgr, "o", state)
        self.assertEqual(state.sort_by, "created_asc")
        handle_key(mgr, "3", state)
        self.assertEqual(state.status_filter, "queued")
        handle_key(mgr, "1", state)
        self.assertEqual(state.status_filter, "all")

    def test_queues_schedules_events_and_settings_tabs(self):
        _, _, mgr = self._mk_mgr()
        state = _TuiState()

        # Switch to Queues tab
        handle_key(mgr, "\t", state)
        self.assertEqual(state.view, "queues")
        handle_key(mgr, "n", state)
        self.assertEqual(state.modal.action_id, "submit_queue")
        _type_str(mgr, state, "nightly")
        handle_key(mgr, "\r", state)
        self.assertIn("nightly", [q.name for q in mgr.list_queues()])

        # Select 'nightly' and toggle concurrency ('s'), then delete it
        state.selected_idx = next(i for i, q in enumerate(mgr.list_queues()) if q.name == "nightly")
        handle_key(mgr, "s", state)
        c1 = next(q.concurrency for q in mgr.list_queues() if q.name == "nightly")
        self.assertEqual(c1, 4)  # default when creating from _open_queue_modal was 1, s flipped 1 -> 4
        handle_key(mgr, "d", state)
        self.assertEqual(state.modal.action_id, "confirm_del_q")
        handle_key(mgr, "\r", state)
        self.assertNotIn("nightly", [q.name for q in mgr.list_queues()])

        # Switch to Schedules tab
        handle_key(mgr, "\t", state)
        self.assertEqual(state.view, "schedules")
        handle_key(mgr, "n", state)
        self.assertEqual(state.modal.action_id, "submit_schedule")
        handle_key(mgr, "DOWN", state)  # at
        _type_str(mgr, state, "03:15")
        handle_key(mgr, "\r", state)
        ss = mgr.list_schedules()
        self.assertEqual(len(ss), 1)
        handle_key(mgr, " ", state)
        self.assertFalse(mgr.list_schedules()[0].enabled)
        handle_key(mgr, "d", state)
        handle_key(mgr, "\r", state)
        self.assertEqual(len(mgr.list_schedules()), 0)

        # Switch to Events tab
        handle_key(mgr, "\t", state)
        self.assertEqual(state.view, "events")
        handle_key(mgr, "f", state)
        self.assertNotEqual(state.event_filter, "all")
        if mgr.store.list_events(10):
            handle_key(mgr, "f", state)  # reset/cycle
            state.event_filter = "all"
            handle_key(mgr, "\r", state)
            self.assertEqual(state.modal.kind, "detail")
            handle_key(mgr, "\x1b", state)

        # Switch to Settings tab
        handle_key(mgr, "\t", state)
        self.assertEqual(state.view, "settings")
        rows = _settings_rows(mgr, state, mgr.get_config())
        key_to_idx = {r["key"]: i for i, r in enumerate(rows)}

        state.selected_idx = key_to_idx["sequential"]
        handle_key(mgr, "RIGHT", state)
        self.assertEqual(mgr.max_concurrent, 1)

        state.selected_idx = key_to_idx["tui_theme"]
        handle_key(mgr, "RIGHT", state)
        self.assertEqual(mgr.get_config()["tui_theme"], "obsidian")

        state.selected_idx = key_to_idx["speed_limit"]
        handle_key(mgr, "\r", state)
        handle_key(mgr, "\x15", state)
        _type_str(mgr, state, "750K")
        handle_key(mgr, "\r", state)
        self.assertEqual(mgr.get_config()["speed_limit"], parse_bytes("750K"))

        state.selected_idx = key_to_idx["domain_limit"]
        handle_key(mgr, "\r", state)
        _type_str(mgr, state, "cdn.test")
        handle_key(mgr, "DOWN", state)
        handle_key(mgr, "\x15", state)
        _type_str(mgr, state, "1M")
        handle_key(mgr, "\r", state)
        self.assertEqual(mgr.get_config()["domain_limits"].get("cdn.test"), 1024 * 1024)

        # Local Web Dashboard toggle inside Settings
        state.selected_idx = key_to_idx["web_server"]
        handle_key(mgr, "\r", state)
        self.assertIsNotNone(state.web_server)
        self.addCleanup(lambda: state.web_server and (state.web_server.shutdown(), state.web_server.server_close()))
        self.assertNotIn("token=", state.web_url)
        from opendl.web.daemon import read_token
        import urllib.request
        tok = read_token(mgr)
        self.assertTrue(tok)
        base_port = state.web_server.server_address[1]
        req = urllib.request.Request(
            f"http://127.0.0.1:{base_port}/api/status",
            headers={"Authorization": f"Bearer {tok}"},
        )
        with urlopen_safe(req, timeout=3) as resp:
            stats = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(stats.get("ok"))
        self.assertIn("total", stats.get("data", {}))
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.web_server)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_mouse_sgr_parsing_and_layout_widths(self):
        self.assertEqual(_parse_ansi_csi("<0;16;3M"), ("MOUSE", 0, 16, 3))
        self.assertEqual(_parse_ansi_csi("<65;10;10M"), ("MOUSE", 65, 10, 10))
        self.assertIsNone(_parse_ansi_csi("<0;16;3m"))

        _, _, mgr = self._mk_mgr()
        for i in range(5):
            mgr.add(f"https://example.com/asset_{i}.zip")
        state = _TuiState()

        # Click "Queues" pill then "Settings" pill
        handle_key(mgr, ("MOUSE", 0, 18, 3), state)
        self.assertEqual(state.view, "queues")
        handle_key(mgr, ("MOUSE", 0, 50, 3), state)
        self.assertEqual(state.view, "settings")
        handle_key(mgr, ("MOUSE", 65, 10, 10), state)
        self.assertEqual(state.selected_idx, 1)

        # Render all key screens at 80x24 and 110x30 cleanly
        for w, h in ((80, 24), (110, 30)):
            state.view = "downloads"
            out_dl = _render_text(build_rich_renderable(mgr, state, term_width=w, term_height=h), width=w, height=h)
            self.assertIn("Downloads", out_dl)

            state.view = "settings"
            out_set = _render_text(build_rich_renderable(mgr, state, term_width=w, term_height=h), width=w, height=h)
            self.assertIn("Sequential Mode", out_set)

            handle_key(mgr, "m", state)
            out_menu = _render_text(build_rich_renderable(mgr, state, term_width=w, term_height=h), width=w, height=h)
            self.assertIn("Menu", out_menu)
            self.assertIn("Actions", out_menu)
            self.assertIn("Help", out_menu)
            handle_key(mgr, "\x1b", state)

            handle_key(mgr, "a", state)
            out_add = _render_text(build_rich_renderable(mgr, state, term_width=w, term_height=h), width=w, height=h)
            self.assertIn("Add Download", out_add)
            handle_key(mgr, "\x1b", state)

        # Direct render_modal_rich sanity
        m = ModalState(kind="form", action_id="x", title="Test Modal", fields=[FormField("a", "Field", "text", "val")])
        handle_modal_key(m, "RIGHT")
        self.assertIsNotNone(render_modal_rich(m, width=80))

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_clickable_buttons_tabs_modals_and_settings(self):
        _, dl, mgr = self._mk_mgr()
        fpath = os.path.join(dl, "click_target.bin")
        with open(fpath, "wb") as fp:
            fp.write(b"click-data")
        j1 = mgr.add("https://example.com/click_target.bin")
        j1.dest = fpath
        j1.status = Status.COMPLETED
        mgr.store.upsert_job(j1)
        j2 = mgr.add("https://example.com/second_item.bin")

        state = _TuiState()

        def click_hit(predicate):
            build_rich_renderable(mgr, state, term_width=110, term_height=28)
            for row, x0, x1, hit in state.hitboxes:
                if predicate(hit):
                    col = (x0 + x1) // 2
                    handle_key(mgr, ("MOUSE", 0, col, row), state)
                    return hit
            self.fail(f"no hitbox matched predicate in {state.hitboxes}")

        # 1. Click 'm menu' button -> opens unified Menu, then click "Sequential mode"
        click_hit(lambda h: h == ("key", "m"))
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.kind, "menu_overlay")
        seq_idx = next(i for i, it in enumerate(state.modal.items) if it.get("cmd") == "toggle_seq")
        # Scroll to it by typing "sequential" so it's visible on screen before clicking
        _type_str(mgr, state, "sequential")
        click_hit(lambda h: h == ("modal_menu", seq_idx))
        self.assertIsNone(state.modal)
        self.assertEqual(mgr.max_concurrent, 1)

        # 2. Click [SEQ] header badge to toggle back to parallel
        click_hit(lambda h: h == ("key", "s"))
        self.assertEqual(mgr.max_concurrent, 4)

        # 3. Click [a] Add button -> click sequential toggle field -> click [Cancel] button
        click_hit(lambda h: h == ("key", "a"))
        self.assertEqual(state.modal.action_id, "submit_add")
        click_hit(lambda h: h == ("modal_field", 2))
        self.assertTrue(state.modal.fields[2].value)
        click_hit(lambda h: h == ("modal_cancel", True))
        self.assertIsNone(state.modal)

        # 4. Click mark_row checkbox on row 0, then click row 1: selects only, no modal
        click_hit(lambda h: h == ("mark_row", 0))
        self.assertEqual(len(state.marked), 1)
        state.marked.clear()
        state.selected_idx = 0
        # Rows are sorted created_desc, so row 0 is j2, row 1 is j1 (completed with file)
        click_hit(lambda h: h == ("row", 1))
        self.assertEqual(state.selected_idx, 1)
        self.assertIsNone(state.modal)

        # Copy URL from the panel works inline; no detail modal appears and Verify Hash is omitted
        click_hit(lambda h: h == ("inspector_cmd", "copy_url"))
        self.assertIsNone(state.modal)
        self.assertFalse(any(h == ("inspector_cmd", "verify_checksum") for _, _, _, h in state.hitboxes))

        # 5. Click [d] Del button -> click Cancel button, then [d] Del -> click Keep File(s)
        click_hit(lambda h: h == ("key", "d"))
        self.assertEqual(state.modal.action_id, "confirm_delete")
        click_hit(lambda h: h == ("modal_btn", 2))  # Cancel
        self.assertIsNone(state.modal)
        self.assertIsNotNone(mgr.get(j1.id))
        click_hit(lambda h: h == ("key", "d"))
        click_hit(lambda h: h == ("modal_btn", 0))  # Keep File(s)
        self.assertIsNone(mgr.get(j1.id))
        self.assertTrue(os.path.exists(fpath))
        _ = j2

        # 6. Click SCHEDULES tab -> click [n] New Sched button -> type 'at' -> click Submit -> click [YES] toggle pill
        click_hit(lambda h: h == ("tab", "schedules"))
        self.assertEqual(state.view, "schedules")
        click_hit(lambda h: h == ("key", "n"))
        self.assertEqual(state.modal.action_id, "submit_schedule")
        handle_key(mgr, "DOWN", state)
        _type_str(mgr, state, "05:45")
        click_hit(lambda h: h == ("modal_submit", True))
        self.assertIsNone(state.modal)
        self.assertEqual(len(mgr.list_schedules()), 1)
        click_hit(lambda h: h == ("sched_toggle", 0))
        self.assertFalse(mgr.list_schedules()[0].enabled)

        # 7. Click SETTINGS tab -> click Toggle on sequential (row 1) -> click [▶] on theme
        click_hit(lambda h: h == ("tab", "settings"))
        self.assertEqual(state.view, "settings")
        rows = _settings_rows(mgr, state, mgr.get_config())
        k2i = {r["key"]: i for i, r in enumerate(rows)}
        click_hit(lambda h: h == ("setting_act", k2i["sequential"]))
        self.assertEqual(mgr.max_concurrent, 1)
        click_hit(lambda h: h == ("setting_delta", k2i["tui_theme"], 1))
        self.assertEqual(mgr.get_config()["tui_theme"], "obsidian")

    def test_windows_vt_mouse_read_key(self):
        import types
        from unittest import mock
        from opendl.tui import app as tui

        seq = [bytes([b]) for b in b"\x1b[<0;14;5M"]
        fake_msvcrt = types.SimpleNamespace(
            kbhit=lambda: bool(seq),
            getch=lambda: seq.pop(0),
        )
        with mock.patch.object(tui.os, "name", "nt"), mock.patch.dict("sys.modules", {"msvcrt": fake_msvcrt}):
            got = tui._read_key()
        self.assertEqual(got, ("MOUSE", 0, 14, 5))

    def test_windows_win32_mouse_and_key_records(self):
        import ctypes
        import types
        from unittest import mock
        from opendl.tui import app as tui

        _INPUT_RECORD, _CSBI = tui._win_console_types()
        tui._WIN_MOUSE_PREV_BTN = 0

        # Build queue: hover (ignored), left press at (9, 2), left release, wheel up, key UP
        r_hover = _INPUT_RECORD()
        r_hover.EventType = 0x0002
        r_hover.Event.MouseEvent.dwMousePosition.X = 1
        r_hover.Event.MouseEvent.dwMousePosition.Y = 1
        r_hover.Event.MouseEvent.dwEventFlags = 0x0001  # MOUSE_MOVED

        r_click = _INPUT_RECORD()
        r_click.EventType = 0x0002
        r_click.Event.MouseEvent.dwMousePosition.X = 9
        r_click.Event.MouseEvent.dwMousePosition.Y = 2
        r_click.Event.MouseEvent.dwButtonState = 0x0001  # FROM_LEFT_1ST_BUTTON_PRESSED
        r_click.Event.MouseEvent.dwEventFlags = 0

        r_rel = _INPUT_RECORD()
        r_rel.EventType = 0x0002
        r_rel.Event.MouseEvent.dwMousePosition.X = 9
        r_rel.Event.MouseEvent.dwMousePosition.Y = 2
        r_rel.Event.MouseEvent.dwButtonState = 0
        r_rel.Event.MouseEvent.dwEventFlags = 0

        r_wheel = _INPUT_RECORD()
        r_wheel.EventType = 0x0002
        r_wheel.Event.MouseEvent.dwMousePosition.X = 5
        r_wheel.Event.MouseEvent.dwMousePosition.Y = 6
        r_wheel.Event.MouseEvent.dwButtonState = (120 << 16)
        r_wheel.Event.MouseEvent.dwEventFlags = 0x0004  # MOUSE_WHEELED

        r_key = _INPUT_RECORD()
        r_key.EventType = 0x0001
        r_key.Event.KeyEvent.bKeyDown = 1
        r_key.Event.KeyEvent.wVirtualKeyCode = 0x26  # VK_UP

        queue = [r_hover, r_click, r_rel, r_wheel, r_key]

        class FakeK32:
            def GetStdHandle(self, n):
                return 100 if n == -10 else 101

            def GetConsoleMode(self, h, ptr):
                ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))[0] = 0x0047
                return 1

            def GetConsoleScreenBufferInfo(self, h, ptr):
                csbi = _CSBI()
                csbi.srWindow.Left = 0
                csbi.srWindow.Top = 0
                ctypes.memmove(ptr, ctypes.byref(csbi), ctypes.sizeof(_CSBI))
                return 1

            def GetNumberOfConsoleInputEvents(self, h, ptr):
                ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))[0] = len(queue)
                return 1

            def ReadConsoleInputW(self, h, ptr, n, read_ptr):
                if not queue:
                    ctypes.cast(read_ptr, ctypes.POINTER(ctypes.c_uint32))[0] = 0
                    return 1
                item = queue.pop(0)
                ctypes.memmove(ptr, ctypes.byref(item), ctypes.sizeof(_INPUT_RECORD))
                ctypes.cast(read_ptr, ctypes.POINTER(ctypes.c_uint32))[0] = 1
                return 1

        fake_windll = types.SimpleNamespace(kernel32=FakeK32())
        with mock.patch.object(tui.os, "name", "nt"), \
             mock.patch.object(tui.sys.stdin, "isatty", return_value=True), \
             mock.patch.object(ctypes, "windll", fake_windll, create=True):
            ev1 = tui._read_key()  # skips hover, returns click
            ev2 = tui._read_key()  # skips release, returns wheel up
            ev3 = tui._read_key()  # returns VK_UP
        self.assertEqual(ev1, ("MOUSE", 0, 10, 3))
        self.assertEqual(ev2, ("MOUSE", 64, 6, 7))
        self.assertEqual(ev3, "UP")

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_full_viewport_layout_and_inspector_click(self):
        _, dl, mgr = self._mk_mgr()
        fpath = os.path.join(dl, "big_release.iso")
        with open(fpath, "wb") as fp:
            fp.write(b"full-viewport-test")
        j = mgr.add("https://example.com/big_release.iso")
        j.dest = fpath
        j.status = Status.COMPLETED
        mgr.store.upsert_job(j)

        state = _TuiState()
        state.inspector_open = True  # panel is collapsible; this test covers the expanded layout
        # Full viewport height expansion (24 rows at 80x24, 32 rows at 120x32)
        for w, h in ((80, 24), (120, 32)):
            ren = build_rich_renderable(mgr, state, term_width=w, term_height=h)
            txt = _render_text(ren, width=w, height=h)
            self.assertEqual(len(txt.splitlines()), h)
            self.assertIn("q quit", txt)
            self.assertIn("big_release", txt)
            if w >= 106:
                self.assertIn("Inspector", txt)

        # Click Copy URL [y] inside the Live Inspector panel at 120x32
        build_rich_renderable(mgr, state, term_width=120, term_height=32)
        hit_copy = next((h for h in state.hitboxes if h[3] == ("inspector_cmd", "copy_url")), None)
        self.assertIsNotNone(hit_copy)
        r, x0, x1, _ = hit_copy
        handle_key(mgr, ("MOUSE", 0, (x0 + x1) // 2, r), state)
        self.assertIsNone(state.modal)
        self.assertTrue(state.toast)
        _ = j

    def test_real_stdio_handles_rich_file_proxy(self):
        import types
        from unittest import mock
        from opendl.tui import app as tui

        fake_proxy = types.SimpleNamespace(isatty=lambda: False)
        real_tty = types.SimpleNamespace(isatty=lambda: True)
        with mock.patch.object(tui.sys, "stdin", fake_proxy), \
             mock.patch.object(tui.sys, "stdout", fake_proxy), \
             mock.patch.object(tui.sys, "__stdin__", real_tty), \
             mock.patch.object(tui.sys, "__stdout__", real_tty):
            sin, sout = tui._real_stdio()
            raw = tui._RawStdin(mouse=True)
        self.assertIs(sin, real_tty)
        self.assertIs(sout, real_tty)
        self.assertTrue(raw._mouse)

    def test_central_state_dir_and_persisted_download_dir(self):
        from opendl import cli, core
        from opendl.web import daemon
        tmp = tempfile.mkdtemp(prefix="opendl-state-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        state_dir = os.path.join(tmp, "proj_state")
        elsewhere = os.path.join(tmp, "desktop_cwd")
        custom_dl = os.path.join(tmp, "my_downloads")
        os.makedirs(state_dir, exist_ok=True)
        os.makedirs(elsewhere, exist_ok=True)
        old_cwd = os.getcwd()
        old_env = os.environ.get("OPENDL_HOME")
        os.environ["OPENDL_HOME"] = state_dir
        try:
            os.chdir(elsewhere)
            self.assertEqual(os.path.abspath(core.default_db_path("opendl-mcp.db")),
                             os.path.abspath(os.path.join(state_dir, "opendl-mcp.db")))
            args = cli.build_parser().parse_args([])
            mgr = cli._mgr(args)
            try:
                self.assertEqual(os.path.abspath(mgr.db_path), os.path.abspath(os.path.join(state_dir, "opendl.db")))
                self.assertFalse(os.path.exists(os.path.join(elsewhere, "opendl.db")))
                self.assertEqual(os.path.dirname(os.path.abspath(daemon._token_path(mgr))), os.path.abspath(state_dir))
                mgr.update_config(download_dir=custom_dl, auto_categorize=False)
            finally:
                mgr.store.close()

            mgr2 = cli._mgr(cli.build_parser().parse_args([]))
            try:
                self.assertEqual(os.path.abspath(mgr2.db_path), os.path.abspath(os.path.join(state_dir, "opendl.db")))
                self.assertEqual(os.path.abspath(mgr2.download_dir), os.path.abspath(custom_dl))
                self.assertFalse(mgr2.auto_categorize)
            finally:
                mgr2.store.close()
        finally:
            os.chdir(old_cwd)
            if old_env is None:
                os.environ.pop("OPENDL_HOME", None)
            else:
                os.environ["OPENDL_HOME"] = old_env

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_tui_folder_picker_presets_browse_and_save(self):
        td, dl, mgr = self._mk_mgr()
        sub = os.path.join(dl, "sub_games")
        picked = os.path.join(td, "custom_picked")
        os.makedirs(sub, exist_ok=True)
        state = _TuiState()

        # Open the Save Folder picker from the main Downloads view (f shortcut)
        handle_key(mgr, "f", state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.kind, "dir_picker")

        # Fits cleanly at 80x24 and exposes preset + browse hitboxes
        ren_sm = build_rich_renderable(mgr, state, term_width=80, term_height=24)
        txt_sm = _render_text(ren_sm, width=80, height=24)
        self.assertEqual(len(txt_sm.splitlines()), 24)
        self.assertIn("Save This Folder", txt_sm)

        # Browse into subfolder inside modal
        build_rich_renderable(mgr, state, term_width=120, term_height=32)
        sub_idx = next(i for i, it in enumerate(state.modal.items) if os.path.abspath(str(it.get("path"))) == os.path.abspath(sub))
        hit_sub = next(h for h in state.hitboxes if h[3] == ("modal_browse_dir", sub_idx))
        handle_key(mgr, ("MOUSE", 0, (hit_sub[1] + hit_sub[2]) // 2, hit_sub[0]), state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(os.path.abspath(state.modal.fields[0].value), os.path.abspath(sub))

        # Default auto-sort is OFF; toggle ON then OFF and submit browsed/custom path
        self.assertFalse(state.modal.fields[1].value)
        handle_key(mgr, "\x15", state)  # clear path field
        for ch in picked:
            handle_key(mgr, ch, state)
        hit_tog = next(h for h in state.hitboxes if h[3] == ("modal_field", 1))
        handle_key(mgr, ("MOUSE", 0, (hit_tog[1] + hit_tog[2]) // 2, hit_tog[0]), state)
        self.assertTrue(state.modal.fields[1].value)
        handle_key(mgr, ("MOUSE", 0, (hit_tog[1] + hit_tog[2]) // 2, hit_tog[0]), state)
        self.assertFalse(state.modal.fields[1].value)
        hit_save = next(h for h in state.hitboxes if h[3] == ("modal_submit", True))
        handle_key(mgr, ("MOUSE", 0, (hit_save[1] + hit_save[2]) // 2, hit_save[0]), state)
        self.assertIsNone(state.modal)
        self.assertEqual(os.path.abspath(mgr.download_dir), os.path.abspath(picked))
        self.assertFalse(mgr.auto_categorize)

        # Open via shortcut 'f' and click 1-click Preset (e.g. Project/Downloads inside sandboxed OPENDL_HOME)
        proj_home = os.path.join(td, "proj_home")
        os.makedirs(proj_home, exist_ok=True)
        old_env = os.environ.get("OPENDL_HOME")
        os.environ["OPENDL_HOME"] = proj_home
        try:
            handle_key(mgr, "f", state)
            self.assertIsNotNone(state.modal)
            build_rich_renderable(mgr, state, term_width=120, term_height=32)
            proj_idx = next(
                i for i, p in enumerate(state.modal.payload["presets"])
                if "Project/Downloads" in p["label"]
            )
            hit_p = next(h for h in state.hitboxes if h[3] == ("modal_preset", proj_idx))
            handle_key(mgr, ("MOUSE", 0, (hit_p[1] + hit_p[2]) // 2, hit_p[0]), state)
            self.assertIsNone(state.modal)
            self.assertEqual(os.path.abspath(mgr.download_dir), os.path.abspath(os.path.join(proj_home, "Downloads")))
        finally:
            if old_env is None:
                os.environ.pop("OPENDL_HOME", None)
            else:
                os.environ["OPENDL_HOME"] = old_env


class TestTuiDesignPolish(_TempMixin, unittest.TestCase):
    """Command palette, inspector tabs, visual range, context menu, overflow footer, paste, sparkline."""

    def _mk_mgr(self):
        td = self.mktempdir()
        dl = os.path.join(td, "dl")
        os.makedirs(dl, exist_ok=True)
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(td, "opendl.db"))
        self.addCleanup(_close_mgr, mgr)
        return td, dl, mgr

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_command_palette_open_filter_and_run(self):
        from opendl.tui.modals import menu_matches
        _, _, mgr = self._mk_mgr()
        mgr.add("https://example.com/pal_one.bin")
        state = _TuiState()
        # ':' and Ctrl+K both open the unified Menu on the Actions tab (no job rows)
        handle_key(mgr, ":", state)
        self.assertEqual(state.modal.kind, "menu_overlay")
        self.assertEqual(state.modal.payload["tab"], "actions")
        _type_str(mgr, state, "all settings")
        self.assertTrue(menu_matches(state.modal))
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(state.view, "settings")

        handle_key(mgr, "\x0b", state)  # Ctrl+K reopens unified Menu
        self.assertEqual(state.modal.kind, "menu_overlay")
        # Job entries are removed from Menu; searching a job filename yields no matching actions
        _type_str(mgr, state, "pal_one")
        self.assertEqual(menu_matches(state.modal), [])
        txt = _render_text(build_rich_renderable(mgr, state, term_width=100, term_height=28), width=100, height=28)
        self.assertIn("no matching actions", txt)
        handle_key(mgr, "\x1b", state)  # clears query
        self.assertEqual(state.modal.payload["query"], "")
        handle_key(mgr, "\x1b", state)  # closes overlay
        self.assertIsNone(state.modal)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_inspector_tabs_and_segments(self):
        _, dl, mgr = self._mk_mgr()
        j = mgr.add("https://example.com/seg.bin")
        j.dest = os.path.join(dl, "seg.bin")
        mgr.store.upsert_job(j)
        with open(j.dest + ".opendl", "w", encoding="utf-8") as f:
            json.dump({"version": 2, "total": 200, "spans": [[0, 50, 99], [100, 50, 199]]}, f)
        state = _TuiState()
        for expected in ("progress", "conns", "events", "overview"):
            handle_key(mgr, "i", state)
            self.assertEqual(state.inspector_tab, expected)
        state.inspector_tab = "progress"
        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=32), width=120, height=32)
        self.assertIn("Blocks", txt)
        self.assertIn("Conns", txt)

    def test_visual_range_selection(self):
        _, _, mgr = self._mk_mgr()
        for i in range(5):
            mgr.add(f"https://example.com/vis_{i}.bin")
        state = _TuiState()
        handle_key(mgr, "V", state)
        self.assertIsNotNone(state.visual_anchor)
        handle_key(mgr, "DOWN", state)
        handle_key(mgr, "DOWN", state)
        self.assertEqual(len(state.marked), 3)
        handle_key(mgr, "\x1b", state)
        self.assertIsNone(state.visual_anchor)
        self.assertEqual(len(state.marked), 3)  # selection is kept after leaving visual mode

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_footer_overflow_and_mode_line(self):
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        txt = _render_text(build_rich_renderable(mgr, state, term_width=80, term_height=24), width=80, height=24)
        self.assertIn("q quit", txt)
        self.assertIn("m menu", txt)
        self.assertNotIn("More [:]", txt)
        self.assertNotIn("Help [?]", txt)
        self.assertNotIn("Quick Actions", txt)
        self.assertNotIn("-- NORMAL --", txt)
        self.assertNotIn("tick:", txt)
        self.assertNotIn("focus:insp", txt)
        handle_key(mgr, "V", state)
        txt2 = _render_text(build_rich_renderable(mgr, state, term_width=80, term_height=24), width=80, height=24)
        self.assertIn("VISUAL", txt2)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_right_click_row_opens_job_menu(self):
        _, _, mgr = self._mk_mgr()
        mgr.add("https://example.com/ctx_a.bin")
        mgr.add("https://example.com/ctx_b.bin")
        state = _TuiState()
        build_rich_renderable(mgr, state, term_width=110, term_height=30)
        hit = next(h for h in state.hitboxes if h[3] == ("row", 0))
        handle_key(mgr, ("MOUSE", 2, (hit[1] + hit[2]) // 2, hit[0]), state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.action_id, "job_menu")
        # Navigate with DOWN to Pause and run with Enter (no 1..9 quick pick)
        pause_idx = next(i for i, it in enumerate(state.modal.items) if it.get("cmd") == "job_toggle")
        for _ in range(pause_idx):
            handle_key(mgr, "DOWN", state)
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(len([j for j in mgr.list() if j.status == Status.PAUSED]), 1)

    def test_paste_clipboard_into_add_modal(self):
        from unittest import mock
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        handle_key(mgr, "a", state)
        with mock.patch("opendl.tui.app._read_clipboard", return_value="https://example.com/pasted.bin"):
            handle_key(mgr, "\x16", state)
        self.assertEqual(state.modal.fields[0].value, "https://example.com/pasted.bin")
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(len(mgr.list()), 1)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_speed_sparkline_samples(self):
        from opendl.tui.app import _sparkline
        self.assertEqual(_sparkline([]), "")
        self.assertEqual(len(_sparkline([0, 1024, 2048])), 3)
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        build_rich_renderable(mgr, state, term_width=120, term_height=30)
        self.assertEqual(len(state.speed_samples), 1)
        state.last_speed_sample = time.time()
        build_rich_renderable(mgr, state, term_width=120, term_height=30)
        self.assertEqual(len(state.speed_samples), 1)  # throttled to >= 0.4s apart

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_inspector_panel_collapses_and_click_reopens(self):
        _, _, mgr = self._mk_mgr()
        mgr.add("https://example.com/toggle_a.bin")
        state = _TuiState()
        self.assertFalse(state.inspector_open)  # default: closed, full-width list

        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=30), width=120, height=30)
        self.assertNotIn("Inspector ·", txt)
        # Single-pane layout keeps the downloads table clean without redundant URL/ID summary lines
        self.assertIn("toggle_a.bin", txt)
        self.assertNotIn("https://example.com", txt)

        handle_key(mgr, "I", state)  # opens and focuses
        self.assertTrue(state.inspector_open)
        self.assertEqual(state.focus, "inspector")
        txt2 = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=30), width=120, height=30)
        self.assertIn("Inspector ·", txt2)

        handle_key(mgr, "I", state)  # closes and returns focus to the list
        self.assertFalse(state.inspector_open)
        self.assertEqual(state.focus, "list")

        # A row click brings the panel back without stealing keyboard focus
        build_rich_renderable(mgr, state, term_width=120, term_height=30)
        hit = next(h for h in state.hitboxes if h[3] == ("row", 0))
        handle_key(mgr, ("MOUSE", 0, (hit[1] + hit[2]) // 2, hit[0]), state)
        self.assertTrue(state.inspector_open)
        self.assertEqual(state.focus, "list")

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_single_line_header_and_inspector_focus(self):
        _, _, mgr = self._mk_mgr()
        mgr.add("https://example.com/focus.bin")
        state = _TuiState()
        # All view tabs are always visible on a single header line (H collapse removed)
        txt = _render_text(build_rich_renderable(mgr, state, term_width=100, term_height=28), width=100, height=28)
        self.assertIn("Downloads", txt)
        self.assertIn("Schedules", txt)
        handle_key(mgr, "H", state)
        txt2 = _render_text(build_rich_renderable(mgr, state, term_width=100, term_height=28), width=100, height=28)
        self.assertIn("Schedules", txt2)

        # The panel toggle needs a wide terminal; re-render so state.wide_term is fresh
        build_rich_renderable(mgr, state, term_width=120, term_height=30)
        handle_key(mgr, "I", state)
        self.assertTrue(state.inspector_open)
        self.assertEqual(state.focus, "inspector")
        handle_key(mgr, "]", state)
        self.assertEqual(state.inspector_tab, "progress")
        handle_key(mgr, "[", state)
        self.assertEqual(state.inspector_tab, "overview")
        handle_key(mgr, "\x1b", state)
        self.assertEqual(state.focus, "list")
        self.assertTrue(state.inspector_open)  # Esc only drops focus, the panel stays
        handle_key(mgr, "I", state)  # second press hides it
        self.assertFalse(state.inspector_open)
        self.assertEqual(state.focus, "list")
        handle_key(mgr, "[", state)  # normal mode again: switch to previous view
        self.assertEqual(state.view, "settings")

    def test_table_options_and_prefs_roundtrip(self):
        from opendl.tui.app import _apply_tui_prefs, _load_tui_prefs, _save_tui_prefs
        td = self.mktempdir()
        p = os.path.join(td, "prefs.json")
        state = _TuiState()
        state.view = "schedules"
        state.sort_by = "speed"
        state.density = "compact"
        state.columns = {"size"}
        state.filters_collapsed = True
        state.inspector_open = True
        _save_tui_prefs(state, p)
        s2 = _TuiState()
        _apply_tui_prefs(s2, _load_tui_prefs(p))
        self.assertEqual(s2.view, "schedules")
        self.assertEqual(s2.sort_by, "speed")
        self.assertEqual(s2.density, "compact")
        self.assertEqual(s2.columns, {"size"})
        self.assertTrue(s2.filters_collapsed)
        self.assertTrue(s2.inspector_open)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_downloads_filter_bar_collapses(self):
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        txt = _render_text(build_rich_renderable(mgr, state, term_width=100, term_height=28), width=100, height=28)
        self.assertIn("2 active 0", txt)
        self.assertNotIn("Save:", txt)  # save location lives in Settings now
        handle_key(mgr, "T", state)
        self.assertTrue(state.filters_collapsed)
        txt2 = _render_text(build_rich_renderable(mgr, state, term_width=100, term_height=28), width=100, height=28)
        self.assertNotIn("2 active 0", txt2)
        self.assertIn("Filter: all", txt2)
        hit = next(h for h in state.hitboxes if h[3] == ("toolbar_toggle", True))
        handle_key(mgr, ("MOUSE", 0, (hit[1] + hit[2]) // 2, hit[0]), state)
        self.assertFalse(state.filters_collapsed)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_sparkline_hidden_when_idle(self):
        from opendl.tui.app import _sparkline
        self.assertEqual(_sparkline([0, 0, 0]), "▁▁▁")
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        for _ in range(2):
            state.last_speed_sample = 0.0
            build_rich_renderable(mgr, state, term_width=120, term_height=30)
        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=30), width=120, height=30)
        self.assertNotIn("▁▁▁", txt)  # no flat cyan line when nothing is downloading

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_table_options_menu_toggles_columns(self):
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        state.view = "settings"
        rows = _settings_rows(mgr, state, mgr.get_config())
        state.selected_idx = next(i for i, r in enumerate(rows) if r["key"] == "table_options")
        handle_key(mgr, "\r", state)
        self.assertEqual(state.modal.action_id, "table_options")
        handle_key(mgr, "\r", state)  # focus=0 -> Size column
        self.assertNotIn("size", state.columns)
        self.assertIsNotNone(state.modal)  # menu reopens for live feedback
        for _ in range(4):
            handle_key(mgr, "DOWN", state)
        handle_key(mgr, "\r", state)  # density
        self.assertEqual(state.density, "compact")
        state.modal = None
        for w, h in ((80, 24), (120, 32)):
            out = _render_text(build_rich_renderable(mgr, state, term_width=w, term_height=h), width=w, height=h)
            self.assertIn("Downloads", out)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_missing_file_detection_redownload_and_status_aware_inspector(self):
        td, dl, mgr = self._mk_mgr()
        srv_root = os.path.join(td, "srv")
        os.makedirs(srv_root, exist_ok=True)
        with open(os.path.join(srv_root, "asset.bin"), "wb") as fp:
            fp.write(b"missing-file-payload-" * 128)
        httpd, port = start_server(srv_root)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        mgr.start()
        j = mgr.add(f"http://127.0.0.1:{port}/asset.bin")
        self.assertTrue(mgr.wait([j.id], timeout=15))
        done = mgr.get(j.id)
        self.assertEqual(done.status, Status.COMPLETED)
        self.assertFalse(done.file_missing)
        self.assertIsNotNone(done.duration)
        self.assertIsNotNone(done.avg_speed)
        self.assertEqual(mgr.stats()["missing"], 0)

        # User deletes the downloaded file externally from the Downloads folder
        os.remove(done.dest)
        reloaded = mgr.get(j.id)
        self.assertTrue(reloaded.file_missing)
        self.assertEqual(mgr.stats()["missing"], 1)
        self.assertEqual(len(mgr.missing_files()), 1)
        self.assertTrue(reloaded.to_dict()["file_missing"])

        # TUI shows missing status + Re-download action in Inspector + warning in bottom bar
        state = _TuiState()
        state.inspector_open = True
        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("missing", txt)
        self.assertIn("Re-download [R]", txt)
        self.assertIn("1 missing on disk", txt)
        self.assertNotIn("Verify Hash", txt)

        # Pressing 'R' re-downloads the missing completed file cleanly
        handle_key(mgr, "R", state)
        self.assertTrue(mgr.wait([j.id], timeout=15))
        restored = mgr.get(j.id)
        self.assertEqual(restored.status, Status.COMPLETED)
        self.assertFalse(restored.file_missing)
        self.assertTrue(os.path.exists(restored.dest))

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_responsive_columns_filename_extension_and_search_by_id(self):
        _, _, mgr = self._mk_mgr()
        j = mgr.add("https://cdn.example.com/courses/part_41_using_the_push_pull_tool_long_name.mp4")
        j.status = Status.PAUSED
        mgr.store.upsert_job(j)

        state = _TuiState()
        state.inspector_open = True
        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        # No ID or Queue column (only default queue exists), extension preserved
        self.assertNotIn("Queue", txt.splitlines()[5])
        self.assertIn(".mp4", txt)
        # Search by ID still works even without ID column
        state.search_query = j.id[:8]
        from opendl.tui.app import _filtered_jobs
        self.assertEqual(len(_filtered_jobs(mgr, state)), 1)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_status_aware_inspector_hides_meaningless_rows(self):
        _, dl, mgr = self._mk_mgr()
        fpath = os.path.join(dl, "done.zip")
        with open(fpath, "wb") as fp:
            fp.write(b"data" * 512)
        j_done = mgr.add("https://example.com/done.zip")
        j_done.dest = fpath
        j_done.status = Status.COMPLETED
        j_done.total = 2048
        j_done.downloaded = 2048
        j_done.started = time.time() - 5
        j_done.finished = time.time()
        j_done.meta["elapsed_seconds"] = 5.0
        mgr.store.upsert_job(j_done)

        j_fail = mgr.add("https://example.com/fail.zip")
        j_fail.status = Status.FAILED
        j_fail.error = "HTTP 404 Not Found"
        j_fail.meta["retry_count"] = 3
        mgr.store.upsert_job(j_fail)

        state = _TuiState()
        state.inspector_open = True
        # Row 0 is j_fail (created_desc)
        txt_fail = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("HTTP 404 Not Found", txt_fail)
        self.assertIn("Retries", txt_fail)
        self.assertIn("Retry [R]", txt_fail)
        self.assertNotIn("unlimited", txt_fail)

        # Row 1 is j_done
        state.selected_idx = 1
        txt_done = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("Duration", txt_done)
        self.assertIn("Avg speed", txt_done)
        self.assertNotIn("Verify Hash", txt_done)
        self.assertNotIn("Speed / ETA", txt_done)
        self.assertNotIn("unlimited", txt_done)

        # Narrow view must NOT show the redundant inline summary/URL footer under the Downloads table
        txt_narrow = _render_text(build_rich_renderable(mgr, state, term_width=88, term_height=24), width=88, height=24)
        self.assertNotIn("https://example.com/done.zip", txt_narrow)
        self.assertNotIn(f"[{j_done.id[:8]}]", txt_narrow)
        # Opening Job Details modal on narrow screen also omits Verify Hash
        handle_key(mgr, "\r", state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.action_id, "job_detail")
        self.assertNotIn("Verify Hash", [b["label"] for b in state.modal.items])

    def test_sequential_pause_starts_next_and_priority_order_and_preempt(self):
        td, dl, mgr = self._mk_mgr()
        srv_root = os.path.join(td, "srv")
        os.makedirs(srv_root, exist_ok=True)
        # Create payload big enough to stay active briefly under a tight speed limit on J1
        with open(os.path.join(srv_root, "slow_first.bin"), "wb") as fp:
            fp.write(b"A" * 200_000)
        with open(os.path.join(srv_root, "second_low.bin"), "wb") as fp:
            fp.write(b"B" * 8_192)
        with open(os.path.join(srv_root, "third_high.bin"), "wb") as fp:
            fp.write(b"C" * 8_192)
        with open(os.path.join(srv_root, "fourth_preempt.bin"), "wb") as fp:
            fp.write(b"D" * 8_192)
        httpd, port = start_server(srv_root)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        # Sequential 1-by-1 mode
        mgr.set_max_concurrent(1)
        j1 = mgr.add(f"http://127.0.0.1:{port}/slow_first.bin", speed_limit=8192, connections=1)
        j_low = mgr.add(f"http://127.0.0.1:{port}/second_low.bin", priority=-1, connections=1)
        j_high = mgr.add(f"http://127.0.0.1:{port}/third_high.bin", priority=1, connections=1)
        mgr.start()

        # Wait for j1 to become ACTIVE (or j_high first since priority DESC!)
        # Actually j_high has priority=1 > j1(0), so j_high runs first! Let's verify priority ordering:
        self.assertTrue(mgr.wait([j_high.id], timeout=15))
        # Now j1 (Normal, slow) should be active while j_low (Low) is queued behind it.
        deadline = time.time() + 10
        while time.time() < deadline:
            cur1 = mgr.get(j1.id)
            if cur1 and cur1.status == Status.ACTIVE:
                break
            time.sleep(0.05)
        self.assertEqual(mgr.get(j1.id).status, Status.ACTIVE)
        self.assertEqual(mgr.get(j_low.id).status, Status.QUEUED)

        # Pause active j1 in sequential 1-by-1 mode -> next queued job (j_low) MUST start automatically!
        self.assertTrue(mgr.pause(j1.id))
        self.assertTrue(mgr.wait([j_low.id], timeout=15))
        self.assertEqual(mgr.get(j_low.id).status, Status.COMPLETED)
        self.assertEqual(mgr.get(j1.id).status, Status.PAUSED)

        # Now resume slow j1 and add j4, then call prioritize_now(j4) to preempt j1!
        mgr.resume(j1.id)
        deadline = time.time() + 10
        while time.time() < deadline:
            if mgr.get(j1.id).status == Status.ACTIVE:
                break
            time.sleep(0.05)
        self.assertEqual(mgr.get(j1.id).status, Status.ACTIVE)

        j4 = mgr.add(f"http://127.0.0.1:{port}/fourth_preempt.bin", connections=1)
        self.assertTrue(mgr.prioritize_now(j4.id))
        # j4 should finish quickly while j1 yielded back to QUEUED (and then j1 resumes automatically!)
        self.assertTrue(mgr.wait([j4.id], timeout=15))
        self.assertEqual(mgr.get(j4.id).status, Status.COMPLETED)
        # Lift speed limit on j1 so it finishes cleanly too
        mgr.set_limit(j1.id, 0)
        self.assertTrue(mgr.wait([j1.id], timeout=15))
        self.assertEqual(mgr.get(j1.id).status, Status.COMPLETED)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_tui_priority_shortcuts_and_badges(self):
        _, _, mgr = self._mk_mgr()
        j = mgr.add("https://example.com/prio_file.zip")
        state = _TuiState()
        state.inspector_open = True

        # Default is Normal (0)
        self.assertEqual(mgr.get(j.id).priority, 0)
        # 'P' cycles Normal -> High -> Low -> Normal
        handle_key(mgr, "P", state)
        self.assertEqual(mgr.get(j.id).priority, 1)
        txt_hi = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("▲", txt_hi)
        self.assertIn("High", txt_hi)

        handle_key(mgr, "P", state)
        self.assertEqual(mgr.get(j.id).priority, -1)
        txt_lo = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("▽", txt_lo)
        self.assertIn("Low", txt_lo)

        handle_key(mgr, ">", state)  # Low -> Normal
        self.assertEqual(mgr.get(j.id).priority, 0)
        handle_key(mgr, ">", state)  # Normal -> High
        self.assertEqual(mgr.get(j.id).priority, 1)
        handle_key(mgr, "<", state)  # High -> Normal
        self.assertEqual(mgr.get(j.id).priority, 0)

        # '!' triggers Download First (High priority)
        mgr.pause(j.id)
        handle_key(mgr, "!", state)
        after = mgr.get(j.id)
        self.assertGreaterEqual(after.priority, 1)
        self.assertEqual(after.status, Status.QUEUED)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_tui_drop_zone_and_paste_opens_new_download_modal_with_duplicate_detection(self):
        from unittest import mock
        from opendl.tui.app import _looks_like_drop_burst, _parse_ansi_csi, _parse_dropped_payload

        td, dl, mgr = self._mk_mgr()
        state = _TuiState()

        # 1) Empty Downloads view displays the animated dashed Drop Zone
        txt_empty = _render_text(build_rich_renderable(mgr, state, term_width=110, term_height=28), width=110, height=28)
        self.assertIn("Drag-and-drop URL or torrent file", txt_empty)

        # 2) Bracketed paste CSI & burst helpers recognize drag/paste cleanly
        self.assertEqual(_parse_ansi_csi("200~"), "PASTE_START")
        self.assertTrue(_looks_like_drop_burst('"C:\\Users\\demo\\ubuntu.torrent"'))
        self.assertTrue(_looks_like_drop_burst("https://example.com/archive.zip"))
        self.assertFalse(_looks_like_drop_burst("abc"))

        # 3) Dropping a quoted PowerShell .torrent path parses cleanly
        tor_path = os.path.join(td, "sample.torrent")
        with open(tor_path, "wb") as fp:
            fp.write(b"d4:infod4:name8:test.isoee")
        parsed_tor = _parse_dropped_payload(f"& '{tor_path}'")
        self.assertIsNotNone(parsed_tor)
        self.assertEqual(parsed_tor["kind"], "torrent")
        self.assertEqual(parsed_tor["filename"], "sample.torrent")

        # 4) Dropping a URL onto the terminal opens the sleek New Download modal with live duplicate detection
        existing_file = os.path.join(dl, "archive.zip")
        with open(existing_file, "wb") as fp:
            fp.write(b"existing-bytes")
        with mock.patch.dict(os.environ, {"OPENDL_TUI_NO_PROBE": "1"}):
            handle_key(mgr, ("PASTE", "https://example.com/archive.zip"), state)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.action_id, "submit_drop_download")
        self.assertEqual(state.modal.title, "New Download")
        self.assertTrue(state.modal.payload["duplicate"]["exists"])

        txt_modal = _render_text(build_rich_renderable(mgr, state, term_width=110, term_height=28), width=110, height=28)
        self.assertIn("New Download", txt_modal)
        self.assertIn("File already exists", txt_modal)
        self.assertIn("Browse Folder", txt_modal)

        # Pressing Enter queues the copy and closes the modal cleanly
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertEqual(len(mgr.list()), 1)

        # 5) Even when jobs exist, pressing 'D' opens the full-pane Drop Zone and Esc closes it
        handle_key(mgr, "D", state)
        self.assertTrue(state.drop_mode)
        txt_drop = _render_text(build_rich_renderable(mgr, state, term_width=110, term_height=28), width=110, height=28)
        self.assertIn("Drag-and-drop URL or torrent file", txt_drop)
        handle_key(mgr, "\x1b", state)
        self.assertFalse(state.drop_mode)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_posix_bracketed_paste_and_unbracketed_drop_single_chunk(self):
        from opendl.tui.app import _parse_posix_rx_buf

        # Single-chunk PTY write (reproduces the buffered sys.stdin.read(1)+select bug on Linux)
        buf = bytearray(b"\x1b[200~https://example.com/linux-drop.iso\x1b[201~")
        got = _parse_posix_rx_buf(buf, read_more=None)
        self.assertEqual(got, ("PASTE", "https://example.com/linux-drop.iso"))
        self.assertEqual(len(buf), 0)

        # Multi-chunk bracketed paste delivered lazily via read_more
        chunks = [b"part2.zip\x1b[201~"]
        buf2 = bytearray(b"\x1b[200~https://example.com/")
        got2 = _parse_posix_rx_buf(buf2, read_more=lambda _t: chunks.pop(0) if chunks else b"")
        self.assertEqual(got2, ("PASTE", "https://example.com/part2.zip"))

        # Standard sequences & bare ESC still work cleanly
        self.assertEqual(_parse_posix_rx_buf(bytearray(b"\x1b"), read_more=lambda _t: b""), "\x1b")
        self.assertEqual(_parse_posix_rx_buf(bytearray(b"\x1b[A")), "UP")
        self.assertEqual(_parse_posix_rx_buf(bytearray(b"\x1bOP")), "F1")
        self.assertEqual(_parse_posix_rx_buf(bytearray(b"\x1b[<0;12;4M")), ("MOUSE", 0, 12, 4))

        # Unbracketed drop burst + multi-byte UTF-8 character
        self.assertEqual(
            _parse_posix_rx_buf(bytearray(b"https://example.com/raw.zip\r\n")),
            ("PASTE", "https://example.com/raw.zip"),
        )
        self.assertEqual(_parse_posix_rx_buf(bytearray("سلام".encode("utf-8"))), "س")

        # Real os.pipe() single-write check on POSIX
        if os.name != "nt":
            from opendl.tui import app as tui_app
            rfd, wfd = os.pipe()
            try:
                os.write(wfd, b"\x1b[200~https://example.com/pty-real.zip\x1b[201~")
                tui_app._POSIX_RX_BUF.clear()
                with os.fdopen(rfd, "rb", closefd=False) as rf:
                    ev = tui_app._posix_read_key(rf)
                self.assertEqual(ev, ("PASTE", "https://example.com/pty-real.zip"))
            finally:
                os.close(rfd)
                os.close(wfd)

        # Dropping while in Drop Zone opens New Download modal (does not exit to empty list)
        _, _, mgr = self._mk_mgr()
        state = _TuiState()
        state.drop_mode = True
        with mock_env_no_probe():
            handle_key(mgr, ("PASTE", "https://example.com/linux-drop.iso"), state)
        self.assertFalse(state.drop_mode)
        self.assertIsNotNone(state.modal)
        self.assertEqual(state.modal.action_id, "submit_drop_download")

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_win_drag_hover_watcher_and_global_d_shortcut(self):
        from opendl.tui.app import _WinDragHoverWatcher

        w = _WinDragHoverWatcher(release_grace=0.2)
        term, explorer = 1001, 2002

        # Pressing inside terminal (normal click/select) never triggers external drag-hover
        self.assertFalse(w.step(True, term, term, 1.00))
        self.assertFalse(w.step(True, term, term, 1.05))
        self.assertFalse(w.step(False, term, term, 1.10))

        # Pressing outside (Explorer) and dragging over terminal triggers hover overlay immediately
        self.assertFalse(w.step(True, explorer, term, 2.00))
        self.assertTrue(w.step(True, term, term, 2.05))
        self.assertFalse(w.step(True, explorer, term, 2.10))
        self.assertTrue(w.step(True, term, term, 2.15))

        # Releasing holds briefly during grace period so drop transitions smoothly, then clears
        self.assertTrue(w.step(False, term, term, 2.20))
        self.assertFalse(w.step(False, term, term, 2.50))

        # Esc dismiss() suppresses hover until next drag
        self.assertFalse(w.step(True, explorer, term, 3.00))
        self.assertTrue(w.step(True, term, term, 3.05))
        w.dismiss()
        self.assertFalse(w.step(True, term, term, 3.10))
        self.assertFalse(w.step(False, term, term, 3.20))

        # Hover overlay renders over non-empty Downloads list & 'D' works from any tab
        _, _, mgr = self._mk_mgr()
        mgr.add("https://example.com/existing.bin")
        state = _TuiState()
        state.drop_hover = True
        txt = _render_text(build_rich_renderable(mgr, state, term_width=110, term_height=28), width=110, height=28)
        self.assertIn("Release file or link here to download", txt)
        state.drop_hover = False
        state.view = "queues"
        handle_key(mgr, "D", state)
        self.assertEqual(state.view, "downloads")
        self.assertTrue(state.drop_mode)

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_drop_modal_duplicate_url_cd_categorized_local_file_and_remote_mgr(self):
        from pathlib import Path
        from types import SimpleNamespace
        from opendl.core.model import Job
        from opendl.core.store import file_uri_to_path, normalize_url_key
        from opendl.tui.app import _parse_dropped_payload, _strip_dropped_token

        td, dl, mgr = self._mk_mgr()
        state = _TuiState()

        # 1) Legacy Windows-style file://C:\... and RFC file:///C:/... both normalize cleanly
        if os.name == "nt":
            self.assertEqual(file_uri_to_path(r"file://C:\Users\demo\my file.png"), r"C:\Users\demo\my file.png")
            self.assertEqual(
                normalize_url_key(r"file://c:\Users\demo\a.png"),
                normalize_url_key("file:///C:/Users/demo/a.png"),
            )
            self.assertEqual(_strip_dropped_token("file:///C:/Users/demo/my%20file.png"), r"C:\Users\demo\my file.png")

        # 2) Dropping a local file with spaces uses valid RFC URI and adds without FileNotFoundError
        src_dir = os.path.join(td, "src files")
        os.makedirs(src_dir, exist_ok=True)
        local_f = os.path.join(src_dir, "hello world.bin")
        with open(local_f, "wb") as fp:
            fp.write(b"local-drop-bytes")
        parsed_local = _parse_dropped_payload(f'"{local_f}"')
        self.assertIsNotNone(parsed_local)
        self.assertTrue(parsed_local["sources"][0].startswith("file:///"))
        self.assertEqual(Path(file_uri_to_path(parsed_local["sources"][0])), Path(local_f))
        handle_key(mgr, ("PASTE", f'"{local_f}"'), state)
        self.assertIsNotNone(state.modal)
        handle_key(mgr, "\r", state)
        self.assertIsNone(state.modal)
        self.assertTrue(os.path.isfile(os.path.join(dl, "hello world.bin")))

        # 3) URL whose saved file has a Content-Disposition name is detected on FIRST drop immediately
        cd_file = os.path.join(dl, "real_report.pdf")
        with open(cd_file, "wb") as fp:
            fp.write(b"%PDF-1.4")
        cd_url = "https://example.com/download?id=42"
        j_cd = Job(url=cd_url, filename="real_report.pdf", dest=cd_file, status=Status.COMPLETED, total=8, downloaded=8)
        mgr.store.upsert_job(j_cd)
        with mock_env_no_probe():
            handle_key(mgr, ("PASTE", cd_url), state)
        self.assertIsNotNone(state.modal)
        self.assertTrue(state.modal.payload["duplicate"]["exists"])
        self.assertEqual(state.modal.payload["duplicate"]["kind"], "completed")
        fn_fld = next(f for f in state.modal.fields if f.key == "filename")
        self.assertEqual(fn_fld.value, "real_report.pdf")
        # Editing filename manually clears duplicate warning
        state.modal.focus_idx = next(i for i, f in enumerate(state.modal.fields) if f.key == "filename")
        handle_key(mgr, "\x15", state)
        _type_str(mgr, state, "brand_new_name.pdf")
        self.assertFalse(state.modal.payload["duplicate"]["exists"])
        state.modal = None

        # 4) Auto-categorized completed file is detected inside its category subfolder
        mgr.update_config(auto_categorize=True)
        arch_dir = os.path.join(dl, "Archive")
        os.makedirs(arch_dir, exist_ok=True)
        arch_file = os.path.join(arch_dir, "bundle.zip")
        with open(arch_file, "wb") as fp:
            fp.write(b"PK\x03\x04")
        j_arch = Job(url="https://example.com/bundle.zip", filename="bundle.zip", dest=arch_file, status=Status.COMPLETED, total=4, downloaded=4)
        mgr.store.upsert_job(j_arch)
        with mock_env_no_probe():
            handle_key(mgr, ("PASTE", "https://example.com/bundle.zip"), state)
        self.assertTrue(state.modal.payload["duplicate"]["exists"])

        # 5) Thread-safe probe result queue sets ui_dirty and drains cleanly on main thread
        probe_info = SimpleNamespace(size=4096, filename="server_final.zip")
        state.modal.payload["user_edited_fn"] = False
        state.modal.payload["probing"] = True
        state.queue_probe_result(state.modal, probe_info)
        self.assertTrue(state.ui_dirty.is_set())
        self.assertTrue(state.drain_probe_results(mgr))
        self.assertFalse(state.modal.payload["probing"])
        self.assertEqual(state.modal.payload["size"], 4096)
        self.assertEqual(next(f for f in state.modal.fields if f.key == "filename").value, "server_final.zip")
        state.modal = None

        # 6) RemoteMgr-shaped object uses check_duplicate/disk_free instead of crashing
        class FakeRemote:
            def get_config(self):
                return {"download_dir": dl}

            def check_duplicate(self, url, dest_dir=None, filename=None):
                return {"exists": True, "kind": "completed", "filename": "remote.zip", "existing_size": 1024, "suggested_name": "remote (1).zip"}

            def disk_free(self, path=None):
                return 10 * 1024 * 1024

        with mock_env_no_probe():
            handle_key(FakeRemote(), ("PASTE", "https://example.com/remote.zip"), state)
        self.assertIsNotNone(state.modal)
        self.assertTrue(state.modal.payload["duplicate"]["exists"])
        self.assertIn("Disk space:", state.modal.payload["size_line"])

    @unittest.skipUnless(_HAS_RICH, "requires the optional 'tui' extra (rich)")
    def test_missing_row_overlay_badge_and_click_redownload(self):
        from opendl.core.model import Job
        from unittest import mock

        _, dl, mgr = self._mk_mgr()
        j = Job(
            url="https://example.com/gone.bin",
            filename="gone.bin",
            dest=os.path.join(dl, "gone.bin"),
            status=Status.COMPLETED,
            total=2048,
            downloaded=2048,
        )
        mgr.store.upsert_job(j)
        state = _TuiState()
        state.inspector_open = False  # default closed view: row itself must be unmistakable
        txt = _render_text(build_rich_renderable(mgr, state, term_width=120, term_height=28), width=120, height=28)
        self.assertIn("! missing", txt)
        self.assertIn("[R] re-download", txt)
        self.assertIn("missing on disk", txt)

        hit_rd = next((h for h in state.hitboxes if h[3] == ("row_redownload", 0)), None)
        self.assertIsNotNone(hit_rd)
        with mock.patch.object(mgr, "refresh", return_value=True) as m_ref:
            handle_key(mgr, ("MOUSE", 0, (hit_rd[1] + hit_rd[2]) // 2, hit_rd[0]), state)
            m_ref.assert_called_once_with(j.id)

    def test_sea_glass_ui_reference_in_docs(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target = "https://github.com/danielsolo707/sea-glass-ui"
        for rel in ("README.md", os.path.join("docs", "wiki", "Web-Dashboard-and-TUI.md"), os.path.join("docs", "wiki", "Home.md")):
            with open(os.path.join(root, rel), encoding="utf-8") as fp:
                self.assertIn(target, fp.read(), f"Missing sea-glass-ui link in {rel}")


def mock_env_no_probe():
    from unittest import mock
    return mock.patch.dict(os.environ, {"OPENDL_TUI_NO_PROBE": "1"})


if __name__ == "__main__":
    unittest.main()
