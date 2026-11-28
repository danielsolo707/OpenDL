"""Tests for `opendl tui --host` RemoteMgr backed by `opendl web` daemon."""
from __future__ import annotations

import os
import tempfile
import threading
import unittest

from opendl.core import DownloadManager
from opendl.web.daemon import _make_handler
from opendl.web.remote import RemoteMgr
from http.server import ThreadingHTTPServer


class TestRemote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-remote-")
        self.mgr = DownloadManager(download_dir=self.tmp, db_path=os.path.join(self.tmp, "t.db")); self.mgr.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.mgr, "tok"))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close(); self.mgr.stop(); self.mgr.store.close()

    def test_list_stats_and_controls(self):
        # unauthorized without token
        with self.assertRaises(RuntimeError) as cm:
            RemoteMgr(self.base).list()
        self.assertIn("401", str(cm.exception))
        r = RemoteMgr(self.base, token="tok")
        self.assertEqual(r.list(), [])
        self.assertTrue(r.stats()["total"] == 0)
        # add a (nonexistent) job -> queued then it will fail; still appears
        j = r.add("http://127.0.0.1:1/nope.bin")
        jid = j.id
        self.assertTrue(jid)
        # remote reads see it
        seen = r.list()
        self.assertTrue(any(x.id == jid for x in seen))
        self.assertTrue(r.remove(jid, purge=True))
        self.assertFalse(any(x.id == jid for x in r.list()))
        # Status validation is real: completed jobs cannot be paused/resumed.
        from opendl.core.model import Job, Status
        done = Job(url="http://127.0.0.1:1/done.bin", dest=os.path.join(self.tmp, "done.bin"),
                   status=Status.COMPLETED)
        self.mgr.store.upsert_job(done)
        self.assertFalse(r.pause(done.id))
        self.assertFalse(r.resume(done.id))
        self.assertTrue(r.set_limit(done.id, 1234))
        self.assertTrue(r.cancel(done.id))
        self.assertTrue(r.remove(done.id, purge=True))
        self.assertFalse(any(x.id == done.id for x in r.list()))
        # concurrency is a real remote knob
        r.set_concurrency(3); self.assertEqual(r.stats()["max_concurrent"], 3)
        # store shim
        self.assertIsInstance(r.store.list_events(), list)
        self.assertIsInstance(r.list_queues(), list)
        self.assertIsInstance(r.list_schedules(), list)

    def test_queue_add(self):
        r = RemoteMgr(self.base, token="tok")
        r.add_queue(type("Q", (), {"name": "nightly", "concurrency": 2})())
        names = [q["name"] for q in r.list_queues()]
        self.assertIn("nightly", names)


if __name__ == "__main__":
    unittest.main()
