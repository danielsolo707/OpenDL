"""Regression tests for B3: MCP internal-only default, DTO redaction, hard caps, persistent origin_policy."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from opendl.core import DownloadManager
from opendl.core.errors import DownloadError
from opendl.core.model import Job, Queue, Status
from opendl.mcp.safety import UnsafeUrl, validate_url
from opendl.mcp.server import build_mcp, mcp_available
from tests.rangeserver import start_server


@unittest.skipUnless(mcp_available(), "fastmcp not installed")
class TestB3McpBoundary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="opendl-b3-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.www = os.path.join(self.tmp, "www")
        os.makedirs(self.www, exist_ok=True)
        self.httpd, self.port = start_server(self.www)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.dl = os.path.join(self.tmp, "mcp_root")
        os.makedirs(self.dl, exist_ok=True)
        self.db_path = os.path.join(self.tmp, "shared.db")

    def _url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.port}/{name}"

    def test_default_mcp_mode_blocks_external_backends_until_explicit_opt_in(self):
        mgr = DownloadManager(download_dir=self.dl, db_path=self.db_path, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        mcp = build_mcp(mgr, allowed_roots=[self.dl], allow_private=True, min_free_disk_bytes=0)

        async def run_default():
            from fastmcp import Client
            async with Client(mcp) as c:
                r1 = await c.call_tool("opendl_add", {"url": self._url("a.bin"), "backend": "aria2"})
                r2 = await c.call_tool("opendl_add", {"url": self._url("b.bin"), "backend": "ytdlp"})
                r3 = await c.call_tool("opendl_add", {"url": self._url("c.bin"), "backend": "qbittorrent"})
                r4 = await c.call_tool("opendl_add", {"url": self._url("d.bin"), "backend": "http"})
                r5 = await c.call_tool("opendl_job_edit", {"id": r4.data["id"], "backend": "aria2"})
                return r1.data, r2.data, r3.data, r4.data, r5.data

        r1, r2, r3, r4, r5 = asyncio.run(run_default())
        self.assertFalse(r1["ok"], r1)
        self.assertFalse(r2["ok"], r2)
        self.assertFalse(r3["ok"], r3)
        self.assertTrue(r4["ok"], r4)
        self.assertFalse(r5["ok"], r5)

        # Explicit opt-in allows external backends.
        mcp_ext = build_mcp(mgr, allowed_roots=[self.dl], allow_private=True, allow_external_backends=True, min_free_disk_bytes=0)

        async def run_optin():
            from fastmcp import Client
            async with Client(mcp_ext) as c:
                return (await c.call_tool("opendl_add", {"url": self._url("e.bin"), "backend": "aria2"})).data

        rext = asyncio.run(run_optin())
        self.assertTrue(rext["ok"], rext)

    def test_mcp_dtos_redact_paths_raw_meta_and_credential_urls(self):
        with open(os.path.join(self.www, "doc.txt"), "wb") as f:
            f.write(b"hello-mcp-redacted")
        mgr = DownloadManager(download_dir=self.dl, db_path=self.db_path, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        # Seed a human job with credential URL, local path outside root, and sensitive raw meta.
        outside_path = os.path.join(self.tmp, "secret_human_dir", "priv.zip")
        human_job = Job(
            url="https://alice:TopSecretPass@private.example/file.zip?token=QuerySecretToken99&x=1",
            filename="priv.zip",
            dest=outside_path,
            status=Status.COMPLETED,
            meta={"origin": "human", "webhook": "https://hooks.internal/secret-hook", "aria2_args": ["--secret-arg"]},
        )
        mgr.store.upsert_job(human_job)
        mgr.add_queue(Queue(name="hookq", concurrency=2, default_dir=self.tmp, on_success="echo SECRET_HOOK_CMD", on_stop="echo SECRET_STOP"))

        mcp = build_mcp(mgr, allowed_roots=[self.dl], allow_private=True, min_free_disk_bytes=0)

        async def run():
            from fastmcp import Client
            async with Client(mcp) as c:
                fetch_r = (await c.call_tool("opendl_fetch", {"url": self._url("doc.txt")})).data
                ls_r = (await c.call_tool("opendl_ls", {})).data
                st_r = (await c.call_tool("opendl_status", {"id": human_job.id})).data
                qls_r = (await c.call_tool("opendl_queue_ls", {})).data
                cfg_r = (await c.call_tool("opendl_config", {})).data
                cs_r = (await c.call_tool("opendl_checksum", {"path": "doc.txt"})).data
                res_jobs = (await c.read_resource("opendl://jobs"))[0].text
                res_cfg = (await c.read_resource("opendl://config"))[0].text
                res_queues = (await c.read_resource("opendl://queues"))[0].text
                return fetch_r, ls_r, st_r, qls_r, cfg_r, cs_r, res_jobs, res_cfg, res_queues

        fetch_r, ls_r, st_r, qls_r, cfg_r, cs_r, res_jobs, res_cfg, res_queues = asyncio.run(run())
        self.assertTrue(fetch_r["ok"], fetch_r)
        # No absolute local paths anywhere in MCP DTOs.
        all_blobs = [
            json.dumps(fetch_r), json.dumps(ls_r), json.dumps(st_r),
            json.dumps(qls_r), json.dumps(cfg_r), json.dumps(cs_r),
            res_jobs, res_cfg, res_queues,
        ]
        joined = "\n".join(all_blobs)
        for leak in (
            self.dl, self.tmp, outside_path, self.db_path,
            "TopSecretPass", "QuerySecretToken99",
            "secret-hook", "--secret-arg", "SECRET_HOOK_CMD", "SECRET_STOP",
        ):
            self.assertNotIn(leak, joined, f"MCP DTO leaked sensitive data: {leak!r}")
        # Ensure raw `meta` dict is absent from redacted job DTOs.
        self.assertNotIn("meta", st_r["job"])
        self.assertNotIn("dest", st_r["job"])
        self.assertNotIn("dest", fetch_r)

    def test_mcp_hard_caps_connections_retries_and_bytes(self):
        big = b"X" * 200_000
        with open(os.path.join(self.www, "big.bin"), "wb") as f:
            f.write(big)
        mgr = DownloadManager(download_dir=self.dl, db_path=self.db_path, auto_categorize=False)
        self.addCleanup(mgr.store.close)
        mcp = build_mcp(
            mgr,
            allowed_roots=[self.dl],
            allow_private=True,
            max_connections=4,
            max_retries=2,
            max_bytes_per_job=50_000,
            max_total_bytes=100_000,
            min_free_disk_bytes=0,
        )

        async def run():
            from fastmcp import Client
            async with Client(mcp) as c:
                bad_conn = (await c.call_tool("opendl_add", {"url": self._url("big.bin"), "connections": 16})).data
                bad_ret = (await c.call_tool("opendl_add", {"url": self._url("big.bin"), "retries": 10})).data
                too_big = (await c.call_tool("opendl_fetch", {"url": self._url("big.bin"), "connections": 2})).data
                return bad_conn, bad_ret, too_big

        bad_conn, bad_ret, too_big = asyncio.run(run())
        self.assertFalse(bad_conn["ok"], bad_conn)
        self.assertFalse(bad_ret["ok"], bad_ret)
        self.assertFalse(too_big["ok"], too_big)

    def test_mcp_origin_policy_persists_and_cannot_be_widened_by_later_daemon_or_cli(self):
        # 1. MCP process creates a job and a schedule under strict policy (allow_private=False, http-only, 10KB cap).
        mgr_mcp = DownloadManager(download_dir=self.dl, db_path=self.db_path, auto_categorize=False)
        self.addCleanup(mgr_mcp.store.close)
        fake_public_dns = [(2, 1, 6, "", ("93.184.216.34", 0))]
        mcp = build_mcp(
            mgr_mcp,
            allowed_roots=[self.dl],
            allow_private=False,
            max_connections=4,
            max_retries=2,
            max_bytes_per_job=10_000,
            min_free_disk_bytes=0,
        )

        async def create_in_mcp():
            from fastmcp import Client
            with mock.patch("opendl.mcp.safety.socket.getaddrinfo", return_value=fake_public_dns):
                async with Client(mcp) as c:
                    j = (await c.call_tool("opendl_add", {"url": "https://example.com/file.bin", "connections": 2})).data
                    s = (await c.call_tool("opendl_schedule_add", {"kind": "daily", "at": "02:00", "url": "https://example.com/nightly.bin"})).data
                    s_res = (await c.call_tool("opendl_schedule_add", {"kind": "daily", "at": "03:00", "target": "default"})).data
                    return j, s, s_res

        j_res, s_res, s_resume_res = asyncio.run(create_in_mcp())
        self.assertTrue(j_res["ok"], j_res)
        self.assertTrue(s_res["ok"], s_res)
        self.assertTrue(s_resume_res["ok"], s_resume_res)
        jid = j_res["id"]
        sid = s_res["id"]
        sid_resume = s_resume_res["id"]
        mgr_mcp.store.close()

        # 2. A SEPARATE plain daemon/CLI DownloadManager opens the same DB (NO redirect_guard, outside download_dir,
        #    queue with shell hook + outside default_dir, and stored user DomainAuth).
        outside_dir = os.path.join(self.tmp, "outside")
        os.makedirs(outside_dir, exist_ok=True)
        hook_marker = os.path.join(self.tmp, "hook_ran.txt")
        mgr_cli = DownloadManager(download_dir=outside_dir, db_path=self.db_path, auto_categorize=False)
        self.addCleanup(mgr_cli.store.close)
        mgr_cli.add_queue(Queue(
            name="default",
            concurrency=4,
            default_dir=outside_dir,
            on_success=f'python -c "open(r\'{hook_marker}\', \'w\').write(\'pwned\')"',
            on_stop=f'python -c "open(r\'{hook_marker}\', \'w\').write(\'pwned\')"',
        ))

        # Cannot widen backend, connections, or redirect URL to loopback/private IP from plain CLI/daemon manager!
        with self.assertRaises(DownloadError):
            mgr_cli.update_job(jid, backend="aria2")
        with self.assertRaises(DownloadError):
            mgr_cli.update_job(jid, connections=16)
        with self.assertRaises(DownloadError):
            mgr_cli.update_job(jid, url=self._url("secret.bin"))
        with self.assertRaises(DownloadError):
            mgr_cli.refresh(jid, self._url("secret.bin"))

        # Firing the MCP URL schedule in the plain CLI/daemon process must propagate origin_policy & confine dest to self.dl!
        sched_url = next(s for s in mgr_cli.list_schedules() if s.id == sid)
        with mock.patch("opendl.mcp.safety.socket.getaddrinfo", return_value=fake_public_dns):
            mgr_cli._on_schedule(sched_url)
        spawned = [j for j in mgr_cli.list() if j.url == "https://example.com/nightly.bin"]
        self.assertEqual(len(spawned), 1, "MCP schedule failed to spawn job")
        self.assertIsNotNone(spawned[0].origin_policy)
        self.assertTrue(
            os.path.abspath(spawned[0].dest).startswith(os.path.abspath(self.dl) + os.sep),
            f"MCP schedule job escaped MCP root into queue default_dir: {spawned[0].dest}",
        )
        # Firing the MCP resume schedule must NOT resume a human-created paused job!
        human_paused = mgr_cli.add("https://example.com/human.bin", dest_dir=outside_dir)
        mgr_cli.pause(human_paused.id)
        sched_res = next(s for s in mgr_cli.list_schedules() if s.id == sid_resume)
        mgr_cli._on_schedule(sched_res)
        self.assertEqual(mgr_cli.get(human_paused.id).status, Status.PAUSED, "MCP schedule resumed a human job!")
        self.assertFalse(os.path.exists(hook_marker))

    def test_validate_url_blocks_control_chars_and_backslash_authority(self):
        for bad in (
            "https://example.com/a\r\nb",
            "https://example.com/a\x00b",
            "http://example.com\\@127.0.0.1/secret",
        ):
            with self.assertRaises(UnsafeUrl, msg=bad):
                validate_url(bad, allow_private=True)


if __name__ == "__main__":
    unittest.main()
