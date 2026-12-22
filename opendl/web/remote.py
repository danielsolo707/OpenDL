"""RemoteMgr: TUI/CLI backed by a running `opendl web`/`opendl server` daemon (HTTP /api + token).

Makes `opendl tui --host http://127.0.0.1:1700 --token T` use the SAME live backend as `opendl web`,
not a separate local DownloadManager.
"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, List, Optional, Sequence

from ..core.model import Status, priority_label
from ..core.net import is_loopback_url, urlopen_safe


class _RemoteStore:
    def __init__(self, mgr: "RemoteMgr"):
        self.mgr = mgr

    def list_events(self, limit: int = 100) -> list:
        lim = max(1, min(int(limit), 500))
        return self.mgr._get(f"/api/events?limit={lim}").get("data", [])[:lim]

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
        self.priority_label = str(d.get("priority_label") or priority_label(self.priority))
        self.queue = d.get("queue", "default")
        self.protocol = d.get("protocol", "http")
        self.backend = d.get("backend", "auto")
        self.total = d.get("total", 0)
        self.downloaded = d.get("downloaded", 0)
        self.speed = d.get("speed", 0.0)
        self.progress = d.get("progress", 0.0)
        self.connections = d.get("connections", 4)
        self.speed_limit = d.get("speed_limit", 0)
        self.retries = d.get("retries", 3)
        self.checksum_type = d.get("checksum_type", "sha256")
        self.checksum = d.get("checksum")
        self.created = d.get("created", 0.0)
        self.started = d.get("started")
        self.finished = d.get("finished")
        self.category = d.get("category")
        self.error = d.get("error")
        self.meta = d.get("meta", {})
        self.file_missing = bool(d.get("file_missing", False))
        self.duration = d.get("duration")
        self.avg_speed = d.get("avg_speed")
        self.retry_count = int(d.get("retry_count", self.meta.get("retry_count", 0) if isinstance(self.meta, dict) else 0) or 0)
        self.transfer = d.get("transfer")
        self.error_info = d.get("error_info")
        self._duplicate = bool(d.get("duplicate", False))
        self._duplicate_action = str(d.get("duplicate_action", "queued"))

    def to_dict(self):
        return dict(self._d)


class RemoteMgr:
    def __init__(self, base_url: str, token: Optional[str] = None, max_concurrent: int = 4):
        self.base_url = base_url if base_url.startswith("http") else f"http://{base_url}"
        self.base_url = self.base_url.rstrip("/")
        self.token = token
        self.max_concurrent = max_concurrent
        self.store = _RemoteStore(self)
        self._tele_cache: dict[str, tuple[float, Optional[dict]]] = {}

    # ---- transport ----
    def _req(self, path: str, data: Optional[dict] = None, method: Optional[str] = None):
        url = self.base_url + path
        body = json.dumps(data).encode() if data is not None else None
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(
            url, data=body, headers=headers,
            method=method or ("POST" if data is not None else "GET"),
        )
        ssl_ctx = ssl._create_unverified_context() if (url.startswith("https://") and is_loopback_url(url)) else None
        try:
            with urlopen_safe(req, timeout=15, ssl_context=ssl_ctx) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw.strip().startswith(("{", "[")) else {"ok": True}
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode(errors="replace")[:500]
            except Exception:
                pass
            raise RuntimeError(f"OpenDL daemon HTTP {e.code} for {path}: {detail or e.reason}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"cannot reach OpenDL daemon at {self.base_url}: {e.reason}") from e

    def _get(self, path: str) -> dict:
        return self._req(path, method="GET")

    def _post(self, path: str, data: Optional[dict] = None) -> dict:
        return self._req(path, data or {}, method="POST")

    # ---- reads ----
    def list(self, status: Optional[str] = None, queue: Optional[str] = None) -> list:
        qs = []
        if status:
            qs.append("status=" + urllib.parse.quote(status))
        if queue:
            qs.append("queue=" + urllib.parse.quote(queue))
        path = "/api/ls" + (("?" + "&".join(qs)) if qs else "")
        jobs = self._get(path).get("data", [])
        out = [_JobView(j) for j in jobs]
        if status:
            out = [j for j in out if j.status.value == status]
        if queue:
            out = [j for j in out if j.queue == queue]
        return out

    def stats(self) -> dict:
        data = self._get("/api/status").get("data", {})
        if isinstance(data, dict) and data.get("max_concurrent"):
            self.max_concurrent = int(data["max_concurrent"])
        return data

    def get(self, job_id: str):
        try:
            r = self._get("/api/jobs/" + urllib.parse.quote(str(job_id), safe=""))
            data = r.get("data")
            if isinstance(data, dict):
                if isinstance(data.get("transfer"), dict):
                    self._tele_cache[str(job_id)] = (time.monotonic(), data["transfer"])
                return _JobView(data)
            return None
        except RuntimeError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise

    def get_transfer_telemetry(self, job_id: str) -> Optional[dict]:
        now = time.monotonic()
        cached = self._tele_cache.get(str(job_id))
        if cached is not None and (now - cached[0]) < 0.4:
            return cached[1]
        j = self.get(job_id)
        if j is not None and isinstance(j.transfer, dict):
            return j.transfer
        return None

    def list_queues(self) -> List[Any]:
        return self.store.list_queues()

    def list_schedules(self) -> List[Any]:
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

    def pause_all(self) -> int:
        return int(self._post("/api/pause_all", {}).get("count", 0))

    def resume_all(self) -> int:
        return int(self._post("/api/resume_all", {}).get("count", 0))

    def cancel_all(self) -> int:
        return int(self._post("/api/cancel_all", {}).get("count", 0))

    def remove(self, job_id: str, purge: bool = False) -> bool:
        return bool(self._post("/api/rm", {"id": job_id, "purge": purge}).get("ok"))

    def set_limit(self, job_id: str, bytes_per_sec: int) -> bool:
        return bool(self._post("/api/limit", {"id": job_id, "bytes_per_sec": int(bytes_per_sec)}).get("ok"))

    def set_concurrency(self, value: int) -> int:
        r = self._post("/api/concurrency", {"value": int(value)})
        if r.get("ok"):
            self.max_concurrent = int(r.get("max_concurrent", value))
        return self.max_concurrent

    def set_max_concurrent(self, value: int) -> int:
        return self.set_concurrency(value)

    def refresh(self, job_id: str, url: Optional[str] = None) -> bool:
        return bool(self._post("/api/refresh", {"id": job_id, "url": url}).get("ok"))

    def set_priority(self, job_id: str, priority, *, preempt: bool = False) -> bool:
        return bool(self._post("/api/priority", {"id": job_id, "priority": priority, "preempt": preempt}).get("ok"))

    def prioritize_now(self, job_id: str) -> bool:
        return bool(self._post("/api/prioritize_now", {"id": job_id}).get("ok"))

    def add_queue(self, q) -> None:
        payload = {
            "name": getattr(q, "name", q),
            "concurrency": getattr(q, "concurrency", 4),
            "priority": getattr(q, "priority", 0),
            "speed_limit": getattr(q, "speed_limit", 0),
            "default_dir": getattr(q, "default_dir", None),
        }
        on_success = getattr(q, "on_success", None)
        on_stop = getattr(q, "on_stop", None)
        if on_success:
            payload["on_success"] = on_success
        if on_stop:
            payload["on_stop"] = on_stop
        self._post("/api/queue_add", payload)

    def remove_queue(self, name: str) -> bool:
        return bool(self._post("/api/queue_rm", {"name": name}).get("ok"))

    def add_schedule(self, s) -> None:
        self._post("/api/schedule", s.to_dict() if hasattr(s, "to_dict") else s)

    def toggle_schedule(self, sid: str, enabled: Optional[bool] = None) -> Optional[bool]:
        r = self._post("/api/schedule_toggle", {"id": sid, "enabled": enabled})
        return r.get("enabled") if r.get("ok") else None

    def remove_schedule(self, sid: str) -> bool:
        return bool(self._post("/api/schedule_rm", {"id": sid}).get("ok"))

    def get_config(self) -> dict:
        cfg = self._get("/api/config").get("data", {})
        if isinstance(cfg, dict) and cfg.get("max_concurrent"):
            self.max_concurrent = int(cfg["max_concurrent"])
        return cfg

    def update_config(self, **kw) -> dict:
        r = self._post("/api/config", {k: v for k, v in kw.items() if v is not None})
        cfg = r.get("data", {})
        if isinstance(cfg, dict) and cfg.get("max_concurrent"):
            self.max_concurrent = int(cfg["max_concurrent"])
        return cfg

    def set_global_speed_limit(self, bytes_per_sec: int, **_kw) -> int:
        cfg = self.update_config(speed_limit=max(0, int(bytes_per_sec)))
        return int(cfg.get("speed_limit", bytes_per_sec))

    def update_job(self, job_id: str, **kw) -> bool:
        return bool(self._post("/api/job_edit", {"id": job_id, **kw}).get("ok"))

    def verify_job_checksum(self, job_id: str, checksum_type: Optional[str] = None) -> dict:
        return self._post("/api/checksum", {"id": job_id, "checksum_type": checksum_type})

    def set_domain_limit(self, domain: str, rate: int) -> dict:
        return self._post("/api/domain_limit", {"domain": domain, "rate": int(rate)}).get("data", {})

    def set_domain_auth(self, domain: str, **kw) -> dict:
        return self._post("/api/domain_auth", {"domain": domain, **kw}).get("data", {})

    def purge_completed(self, remove_files: bool = False) -> int:
        return int(self._post("/api/purge_completed", {"remove_files": remove_files}).get("count", 0))

    def snapshot(self, job_id: Optional[str] = None) -> dict:
        qs = f"?job_id={urllib.parse.quote(job_id)}" if job_id else ""
        return self._get("/api/snapshot" + qs).get("data", {})

    def check_duplicate(self, url: str, dest_dir: Optional[str] = None, filename: Optional[str] = None) -> dict:
        payload: dict[str, Any] = {"url": url}
        if dest_dir:
            payload["dest_dir"] = dest_dir
        if filename:
            payload["filename"] = filename
        res = self._post("/api/check_duplicate", payload)
        data = res.get("data")
        return data if isinstance(data, dict) else {"exists": False}

    def disk_free(self, path: Optional[str] = None) -> int:
        res = self._post("/api/disk_free", {"path": path} if path else {})
        return int(res.get("free_disk_bytes") or 0)

    def wait(self, job_ids: Optional[Sequence[str]] = None, timeout: Optional[float] = None) -> bool:
        end = None if timeout is None else time.time() + timeout
        ids: Optional[set[str]] = set(job_ids) if job_ids else None
        while True:
            jobs = self.list()
            if ids is not None:
                if not ids <= {j.id for j in jobs}:
                    return False
                jobs = [j for j in jobs if j.id in ids]
            pending = [j for j in jobs if j.status in (Status.QUEUED, Status.ACTIVE)]
            if not pending:
                final = [j for j in jobs if ids is None or j.id in ids]
                return all(j.status == Status.COMPLETED for j in final)
            if end is not None and time.time() > end:
                return False
            time.sleep(0.25)

    def stop(self):
        pass
