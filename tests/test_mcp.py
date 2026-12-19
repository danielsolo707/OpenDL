"""OpenDL MCP tests. Real FastMCP in-memory Client roundtrips. Runs on Colab + local."""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import tempfile
import unittest

from tests.rangeserver import start_server

try:
    from opendl.mcp.server import build_mcp, mcp_available
    from opendl.mcp.safety import UnsafeUrl, host_is_blocked, safe_output_path, validate_url, ip_is_blocked
except Exception:  # noqa
    mcp_available = lambda: False  # noqa


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


@unittest.skipUnless(mcp_available(), "fastmcp not installed")
class TestSafety(unittest.TestCase):
    def test_ip_is_blocked(self):
        for ip in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.1", "172.31.255.255", "169.254.169.254",
                   "0.0.0.0", "::1", "fe80::1", "fc00::1", "::ffff:127.0.0.1", "100.100.100.200", "192.0.0.192"):
            self.assertTrue(ip_is_blocked(ip), ip)
        for ip in ("8.8.8.8", "1.1.1.1", "93.184.216.34"):
            self.assertFalse(ip_is_blocked(ip), ip)
        self.assertFalse(ip_is_blocked("not-an-ip"))

    def test_host_is_blocked(self):
        self.assertTrue(host_is_blocked("localhost"))
        self.assertTrue(host_is_blocked("127.0.0.1"))
        self.assertTrue(host_is_blocked("169.254.169.254"))
        self.assertTrue(host_is_blocked("metadata.google.internal"))
        self.assertTrue(host_is_blocked("[::1]"))
        self.assertTrue(host_is_blocked("nonexistent.invalid"))
        # Do not depend on the runner's DNS: pin the resolved address.
        from unittest import mock
        fake = [(2, 1, 6, "", ("93.184.216.34", 0))]
        with mock.patch("opendl.mcp.safety.socket.getaddrinfo", return_value=fake):
            self.assertFalse(host_is_blocked("example.com"))

    def test_validate_url(self):
        from unittest import mock
        fake = [(2, 1, 6, "", ("93.184.216.34", 0))]
        with mock.patch("opendl.mcp.safety.socket.getaddrinfo", return_value=fake):
            self.assertEqual(validate_url("https://example.com/f"), "https://example.com/f")
        for bad in ("http://127.0.0.1/x", "http://localhost/x", "http://169.254.169.254/latest", "http://10.0.0.1",
                    "http://[::1]", "http://0.0.0.0", "file:///etc/passwd", "ftp://example.com/x",
                    "http://user:pass@example.com/x", "gopher://x", "", "magnet:?xt=urn:btih:abc"):
            with self.assertRaises(UnsafeUrl, msg=bad):
                validate_url(bad)
        # torrent only if allowed
        validate_url("magnet:?xt=urn:btih:abc", allowed_schemes=("http", "https", "magnet"), allow_torrent=True)
        # private only if allowed
        validate_url("http://127.0.0.1/x", allow_private=True)

    def test_safe_output_path(self):
        root = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertEqual(safe_output_path(root, "a.txt"), os.path.join(root, "a.txt"))
        self.assertEqual(safe_output_path(root, "../evil.txt"), os.path.join(root, "evil.txt"))  # sanitize strips ..
        for bad in ("a/b", "a\\b", "CON", "..", "."):
            p = safe_output_path(root, bad)
            self.assertTrue(p.startswith(root + os.sep) or p == root, p)


@unittest.skipUnless(mcp_available(), "fastmcp not installed")
class TestMCP(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-mcp-"); self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.www = os.path.join(self.tmp, "www"); os.makedirs(self.www)
        self.httpd, self.port = start_server(self.www)
        self.addCleanup(self.httpd.server_close); self.addCleanup(self.httpd.shutdown)
        self.dl = os.path.join(self.tmp, "dl"); os.makedirs(self.dl)
        from opendl.core import DownloadManager
        self.mgr = DownloadManager(download_dir=self.dl, db_path=os.path.join(self.dl, "t.db")); self.mgr.start()
        self.addCleanup(self.mgr.stop); self.addCleanup(self.mgr.store.close)

    def _mcp(self, **kw):
        # Tests must not depend on the runner's free disk space: the default
        # 256 MiB MCP headroom fails on small tmpfs/CI volumes. Headroom
        # enforcement itself is covered by TestDiskHeadroomPolicy below.
        kw.setdefault("min_free_disk_bytes", 0)
        return build_mcp(self.mgr, allowed_roots=[self.dl], **kw)

    def url(self, name):
        return f"http://127.0.0.1:{self.port}/{name}"

    def test_tools_registered(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                tools = await c.list_tools()
                names = {t.name for t in tools}
                need = {"opendl_add", "opendl_fetch", "opendl_ls", "opendl_status", "opendl_pause", "opendl_resume",
                        "opendl_cancel", "opendl_refresh", "opendl_rm", "opendl_limit", "opendl_wait", "opendl_queue_add",
                        "opendl_queue_ls", "opendl_schedule_add", "opendl_schedule_ls", "opendl_schedule_rm",
                        "opendl_events", "opendl_config", "opendl_checksum", "opendl_stats", "opendl_version"}
                self.assertTrue(need.issubset(names), need - names)
                return names
        names = asyncio.run(run()); self.assertIn("opendl_fetch", names)

    def test_resources_registered(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                res = await c.list_resources()
                uris = {str(r.uri) for r in res}
                return uris
        uris = asyncio.run(run())
        for u in ("opendl://version", "opendl://config", "opendl://jobs", "opendl://queues", "opendl://schedules", "opendl://events"):
            self.assertIn(u, uris, u)

    def test_opendl_fetch_local_and_checksum(self):
        # create a served file
        data = os.urandom(100000)
        src = os.path.join(self.www, "x.bin")
        with open(src, "wb") as f:
            f.write(data)
        sha = hashlib.sha256(data).hexdigest()

        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                r = await c.call_tool("opendl_fetch", {"url": self.url("x.bin"), "checksum": sha})
                return r.data
        res = asyncio.run(run())
        self.assertTrue(res["ok"], res)
        self.assertNotIn("dest", res)
        self.assertEqual(res["filename"], "x.bin")
        self.assertEqual(res["rel_path"], "x.bin")
        actual_path = os.path.join(self.dl, res["rel_path"])
        self.assertTrue(os.path.exists(actual_path))
        self.assertEqual(res["size"], 100000)
        self.assertEqual(res["sha256"], sha)
        self.assertTrue(res["checksum_verified"])
        # confined to allowed root
        self.assertTrue(os.path.abspath(actual_path).startswith(self.dl + os.sep))
        # no secrets in output
        self.assertNotIn("token", {k.lower() for k in res.keys()})

    def test_ssrf_blocked(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=False)) as c:
                outs = []
                for u in ("http://169.254.169.254/latest/meta-data", "http://127.0.0.1/x", "http://localhost/x",
                          "http://10.0.0.1", "http://[::1]", "http://0.0.0.0", "file:///etc/passwd", "ftp://example.com/x",
                          "http://user:pass@example.com/x", "magnet:?xt=urn:btih:abc"):
                    r = await c.call_tool("opendl_fetch", {"url": u})
                    outs.append((u, r.data.get("ok")))
                # also opendl_add SSRF
                r2 = await c.call_tool("opendl_add", {"url": "http://169.254.169.254/"})
                outs.append(("add-meta", r2.data.get("ok")))
                return outs
        for u, ok in asyncio.run(run()):
            self.assertFalse(ok, u)

    def test_add_pause_resume_cancel_rm_limit(self):
        # Throttle initial transfer so pause deterministically runs before completion.
        data = b"hello" * 1200
        src = os.path.join(self.www, "p.bin")
        with open(src, "wb") as f:
            f.write(data)

        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                add = await c.call_tool("opendl_add", {"url": self.url("p.bin"), "speed_limit": 500, "connections": 1})
                jid = add.data["id"]
                st = await c.call_tool("opendl_status", {"id": jid})
                p = await c.call_tool("opendl_pause", {"id": jid})
                r = await c.call_tool("opendl_resume", {"id": jid})
                lim = await c.call_tool("opendl_limit", {"id": jid, "bytes_per_sec": 1234})
                w = await c.call_tool("opendl_wait", {"ids": [jid], "timeout_seconds": 20})
                lst = await c.call_tool("opendl_ls", {"status": "completed"})
                cancel = await c.call_tool("opendl_cancel", {"id": jid})
                rm = await c.call_tool("opendl_rm", {"id": jid, "purge": True})
                return {"jid": jid, "st_ok": st.data["ok"], "p": p.data["ok"], "r": r.data["ok"],
                        "lim": lim.data["ok"], "w": w.data["ok"], "lst_ok": lst.data["ok"], "cancel": cancel.data["ok"], "rm": rm.data["ok"]}
        d = asyncio.run(run())
        self.assertTrue(d["st_ok"]); self.assertTrue(d["p"]); self.assertTrue(d["r"]); self.assertTrue(d["lim"]); self.assertTrue(d["w"]); self.assertTrue(d["lst_ok"]); self.assertTrue(d["cancel"]); self.assertTrue(d["rm"])

    def test_schedule_and_queue(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                qa = await c.call_tool("opendl_queue_add", {"name": "nightly", "concurrency": 2})
                qls = await c.call_tool("opendl_queue_ls", {})
                sa = await c.call_tool("opendl_schedule_add", {"kind": "daily", "at": "02:00", "url": "https://example.com/b.tar.gz"})
                sls = await c.call_tool("opendl_schedule_ls", {})
                srm = await c.call_tool("opendl_schedule_rm", {"id": sa.data["id"]})
                return {"qa": qa.data["ok"], "qls": qls.data["ok"], "sa": sa.data["ok"], "sls": sls.data["ok"], "srm": srm.data["ok"]}
        d = asyncio.run(run())
        for k, v in d.items():
            self.assertTrue(v, k)

    def test_config_no_secrets(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True, token=None)) as c:
                r = await c.call_tool("opendl_config", {})
                v = await c.call_tool("opendl_version", {})
                return r.data, v.data
        cfg, ver = asyncio.run(run())
        blob = str(cfg).lower()
        for bad in ("token", "secret", "password", "api_key"):
            self.assertNotIn(bad, blob, bad)
        self.assertTrue(ver["ok"]); self.assertEqual(ver["mcp_schema"], "opendl.mcp.v1")

    def test_checksum_confined(self):
        data = b"abc"
        p = os.path.join(self.dl, "f.txt")
        with open(p, "wb") as f:
            f.write(data)

        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                ok = await c.call_tool("opendl_checksum", {"path": "f.txt", "checksum_type": "sha256"})
                bad = await c.call_tool("opendl_checksum", {"path": "../../etc/passwd"})
                outside = await c.call_tool("opendl_checksum", {"path": "/etc/passwd"})
                return ok.data, bad.data, outside.data
        ok, bad, outside = asyncio.run(run())
        self.assertTrue(ok["ok"]); self.assertEqual(ok["checksum"], hashlib.sha256(b"abc").hexdigest())
        self.assertFalse(bad["ok"]); self.assertFalse(outside["ok"])

    def test_resource_jobs(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=True)) as c:
                content = await c.read_resource("opendl://jobs")
                ver = await c.read_resource("opendl://version")
                return content[0].text, ver[0].text
        jobs, ver = asyncio.run(run())
        self.assertIn("[", jobs); self.assertIn("opendl", ver)

    def test_schedule_ssrf_and_config_resource_safety(self):
        async def run():
            from fastmcp import Client
            async with Client(self._mcp(allow_private=False)) as c:
                bad_sch = await c.call_tool("opendl_schedule_add", {"kind": "daily", "at": "01:00", "url": "http://169.254.169.254/"})
                cfg_res = await c.read_resource("opendl://config")
                return bad_sch.data, cfg_res[0].text
        bad_sch, cfg_text = asyncio.run(run())
        self.assertFalse(bad_sch["ok"])
        self.assertNotIn("worker_id", cfg_text)
        self.assertNotIn("_lock", cfg_text)


class TestDiskHeadroomPolicy(unittest.TestCase):
    """Free-disk headroom is enforced from the policy value, with the actual
    filesystem reading mocked so the result never depends on the runner."""

    def test_headroom_enforced_and_zero_disables_it(self):
        from collections import namedtuple
        from unittest import mock

        from opendl.core.errors import DownloadError
        from opendl.core.policy import check_policy_disk_budget

        usage = namedtuple("usage", "total used free")(total=512, used=300, free=212)
        target = os.path.join(tempfile.gettempdir(), "opendl-headroom-target.bin")
        with mock.patch("opendl.core.policy.shutil.disk_usage", return_value=usage):
            # 212 bytes free < 256 required headroom -> rejected.
            with self.assertRaises(DownloadError):
                check_policy_disk_budget({"min_free_disk_bytes": 256}, target)
            # Projected download that would eat into the headroom -> rejected.
            with self.assertRaises(DownloadError):
                check_policy_disk_budget({"min_free_disk_bytes": 200}, target, projected_bytes=50)
            # Headroom satisfied, and 0 (what the MCP tests use) disables it.
            check_policy_disk_budget({"min_free_disk_bytes": 200}, target, projected_bytes=10)
            check_policy_disk_budget({"min_free_disk_bytes": 0}, target, projected_bytes=10_000)


@unittest.skipUnless(mcp_available(), "fastmcp not installed")
class TestTokenVerifier(unittest.TestCase):
    def test_static_token_verifier(self):
        from opendl.mcp.server import _make_verifier
        v = _make_verifier("secret-token")
        self.assertIsNotNone(v)
        async def run():
            good = await v.verify_token("secret-token")
            bad = await v.verify_token("nope")
            return good, bad
        good, bad = asyncio.run(run())
        self.assertIsNotNone(good); self.assertIsNone(bad)
        self.assertIsNone(_make_verifier(None))

    def test_mcp_stdio_legacy_and_no_banner_handshake(self):
        import json
        import shutil
        import subprocess
        import sys
        import tempfile
        td = tempfile.mkdtemp(prefix="opendl-mcp-stdio-")
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        p = subprocess.Popen(
            [sys.executable, "-B", "-m", "opendl.mcp.server", "--root", td, "--db", os.path.join(td, "mcp.db"), "--protocol", "legacy"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        probe = json.dumps({
            "jsonrpc": "2.0", "id": "probe-1", "method": "server/discover",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
        }) + "\n"
        init = json.dumps({
            "jsonrpc": "2.0", "id": 2, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "opencode", "version": "1.0"}},
        }) + "\n"
        out, err = p.communicate(probe + init, timeout=15)
        self.assertEqual(p.returncode, 0, err)
        lines = [json.loads(line) for line in out.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertIn("error", lines[0])
        self.assertEqual(lines[1].get("id"), 2)
        self.assertEqual(lines[1]["result"]["serverInfo"]["name"], "opendl")
        from opendl import __version__
        self.assertEqual(lines[1]["result"]["serverInfo"]["version"], __version__)

    def test_default_db_is_unified_and_purge_completed_blocks_outside_root(self):
        from opendl.core.manager import default_db_path
        from opendl.core.model import Job, Status

        # Default DB unification: default_db_path() is opendl.db
        self.assertTrue(default_db_path().endswith(os.sep + "opendl.db"))

        # Seed out-of-root FAILED and COMPLETED files in another dir
        outside_dir = tempfile.mkdtemp(prefix="opendl-outside-")
        self.addCleanup(shutil.rmtree, outside_dir, ignore_errors=True)
        secret_failed = os.path.join(outside_dir, "keep-failed.txt")
        secret_done = os.path.join(outside_dir, "keep-done.txt")
        with open(secret_failed, "wb") as f:
            f.write(b"important1")
        with open(secret_done, "wb") as f:
            f.write(b"important2")

        dl = tempfile.mkdtemp(prefix="opendl-mcp-purge-")
        self.addCleanup(shutil.rmtree, dl, ignore_errors=True)
        from opendl.core import DownloadManager
        mgr = DownloadManager(download_dir=dl, db_path=os.path.join(dl, "u.db"))
        self.addCleanup(mgr.store.close)
        j_fail = Job(url="https://example.com/f", dest=secret_failed, status=Status.FAILED)
        j_done = Job(url="https://example.com/d", dest=secret_done, status=Status.COMPLETED)
        mgr.store.upsert_job(j_fail)
        mgr.store.upsert_job(j_done)

        async def run():
            from fastmcp import Client
            async with Client(build_mcp(mgr, allowed_roots=[dl], allow_private=True, min_free_disk_bytes=0)) as c:
                res = await c.call_tool("opendl_purge_completed", {"remove_files": True})
                return res.data

        out = asyncio.run(run())
        self.assertFalse(out["ok"])
        self.assertIn("outside allowed roots", out["error"])
        self.assertTrue(os.path.exists(secret_failed))
        self.assertTrue(os.path.exists(secret_done))


if __name__ == "__main__":
    unittest.main()
