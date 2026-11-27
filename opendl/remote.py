"""RemoteMgr: TUI/CLI backed by a running `opendl web`/`opendl server` daemon (HTTP /api + token).

Makes `opendl tui --host http://127.0.0.1:1700 --token T` use the SAME live backend as `opendl web`,
not a separate local DownloadManager.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Optional

from .model import Status


class _RemoteStore:
    def __init__(self, mgr: "RemoteMgr"):
        self.mgr = mgr

    def list_events(self, limit: int = 100) -> list:
        return self.mgr._get("/api/events").get("data", [])[:limit]

    def list_queues(self) -> list:
        return self.mgr._get("/api/queues").get("data", [])

    def list_schedules(self) -> list:
        return self.mgr._get("/api/schedules").get("data", [])

    def close(self):
        pass


class _JobView:
    """Wrap a job dict to look like `Job` for TUI."""
    def __init__(self, d: dict):
        self._d = d
        self.id = d.get("id", "")
        self.url = d.get("url", "")
        self.filename = d.get("filename")
        self.dest = d.get("dest")
        self.status = Status(d.get("status", "queued"))
        self.priority = d.get("priority", 0)
        self.queue = d.get("queue", "default")
        self.protocol = d.get("protocol", "http")
        self.backend = d.get("backend", "auto")
        self.total = d.get("total", 0)
        self.downloaded = d.get("downloaded", 0)
        self.speed = d.get("speed", 0.0)
        self.progress = d.get("progress", 0.0)
        self.category = d.get("category")
        self.error = d.get("error")
        self.meta = d.get("meta", {})

    def to_dict(self):
        return dict(self._d)


class RemoteMgr:
    def __init__(self, base_url: str, token: Optional[str] = None, max_concurrent: int = 4):
        self.base_url = base_url if base_url.startswith("http") else f"http://{base_url}"
        self.base_url = self.base_url.rstrip("/")
        self.token = token
        self.max_concurrent = max_concurrent
        self.store = _RemoteStore(self)

    # ---- transport ----
    def _req(self, path: str, data: Optional[dict] = None, method: Optional[str] = None):
        url = self.base_url + path
        body = json.dumps(data).encode() if data is not None else None
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, data=body, headers=headers, method=method or ("POST" if data is not None else "GET"))
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw.strip().startswith(("{", "[")) else {"ok": True}

    def _get(self, path: str) -> dict:
        return self._req(path, method="GET")

    def _post(self, path: str, data: Optional[dict] = None) -> dict:
        return self._req(path, data or {}, method="POST")

    # ---- reads ----
    def list(self, status: Optional[str] = None, queue: Optional[str] = None) -> list:
        jobs = self._get("/api/ls").get("data", [])
        out = [_JobView(j) for j in jobs]
        if status:
            out = [j for j in out if j.status.value == status]
        if queue:
            out = [j for j in out if j.queue == queue]
        return out

    def stats(self) -> dict:
        return self._get("/api/status").get("data", {})

    def get(self, job_id: str):
        for j in self.list():
            if j.id == job_id:
                return j
        return None

    def list_queues(self) -> list:
        return self.store.list_queues()

    def list_schedules(self) -> list:
        return self.store.list_schedules()

    # ---- controls ----
    def add(self, url: str, **kw) -> _JobView:
        data = {"url": url, **kw}
        r = self._post("/api/add", data)
        jobs = r.get("data", [])
        return _JobView(jobs[0]) if jobs else _JobView({"url": url, "status": "queued"})

    def pause(self, job_id: str) -> bool:
        return bool(self._post("/api/pause", {"id": job_id}).get("ok"))

    def resume(self, job_id: str) -> bool:
        return bool(self._post("/api/resume", {"id": job_id}).get("ok"))

    def cancel(self, job_id: str) -> bool:
        return bool(self._post("/api/cancel", {"id": job_id}).get("ok"))

    def remove(self, job_id: str, purge: bool = False) -> bool:
        return bool(self._post("/api/rm", {"id": job_id, "purge": purge}).get("ok"))

    def set_limit(self, job_id: str, bytes_per_sec: int) -> bool:
        return bool(self._post("/api/limit", {"id": job_id, "bytes_per_sec": int(bytes_per_sec)}).get("ok"))

    def refresh(self, job_id: str, url: Optional[str] = None) -> bool:
        return bool(self._post("/api/refresh", {"id": job_id, "url": url}).get("ok"))

    def add_queue(self, q) -> None:
        self._post("/api/queue_add", {"name": getattr(q, "name", q), "concurrency": getattr(q, "concurrency", 4)})

    def add_schedule(self, s) -> None:
        self._post("/api/schedule", s.to_dict() if hasattr(s, "to_dict") else s)

    def stop(self):
        pass
