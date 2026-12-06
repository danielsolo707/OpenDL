"""SQLite persistence for jobs, queues, schedules, events."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Optional
from urllib.parse import urlparse, urlunparse

from .model import Event, Job, Queue, Schedule, Status


def normalize_url_key(url: str) -> str:
    """Canonical key for duplicate-URL detection across CLI, Web, and MCP."""
    raw = (url or "").strip()
    if not raw:
        return ""
    p = urlparse(raw)
    scheme = p.scheme.lower()
    if scheme in ("http", "https"):
        host = (p.hostname or "").lower()
        port = p.port
        if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
            port = None
        netloc = f"[{host}]" if ":" in host and not host.startswith("[") else host
        if port is not None:
            netloc = f"{netloc}:{port}"
        path = p.path or "/"
        return urlunparse((scheme, netloc, path, p.params, p.query, ""))
    return raw

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, url TEXT, filename TEXT, dest TEXT, status TEXT,
  priority INTEGER, queue TEXT, protocol TEXT, backend TEXT, total INTEGER,
  downloaded INTEGER, speed REAL, connections INTEGER, speed_limit INTEGER,
  retries INTEGER, checksum_type TEXT, checksum TEXT, category TEXT,
  schedule_id TEXT, created REAL, started REAL, finished REAL, error TEXT, meta TEXT,
  worker TEXT, heartbeat REAL
);
CREATE TABLE IF NOT EXISTS queues (
  name TEXT PRIMARY KEY, concurrency INTEGER, priority INTEGER, speed_limit INTEGER,
  default_dir TEXT, on_success TEXT, on_stop TEXT
);
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY, target TEXT, kind TEXT, at TEXT, interval_seconds INTEGER,
  days TEXT, start TEXT, stop TEXT, tz TEXT, enabled INTEGER, queue TEXT, url TEXT,
  last_fired REAL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT, job_id TEXT, queue TEXT, time REAL, data TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_queue ON jobs(queue);
CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs(status, created);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                self.db.execute("PRAGMA busy_timeout=30000")
                self.db.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.Error:
                pass
            self.db.executescript(SCHEMA)
            self._migrate()
            self.db.commit()

    def _migrate(self) -> None:
        """Add columns introduced after the first schema version (idempotent)."""
        def cols(table: str) -> set:
            return {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}

        job_cols = cols("jobs")
        if "worker" not in job_cols:
            self.db.execute("ALTER TABLE jobs ADD COLUMN worker TEXT")
        if "heartbeat" not in job_cols:
            self.db.execute("ALTER TABLE jobs ADD COLUMN heartbeat REAL")
        sch_cols = cols("schedules")
        if "last_fired" not in sch_cols:
            self.db.execute("ALTER TABLE schedules ADD COLUMN last_fired REAL")

    def close(self):
        with self.lock:
            self.db.close()

    # ---------- jobs ----------
    def _job_from_row(self, r) -> Job:
        return Job(
            id=r["id"], url=r["url"], filename=r["filename"], dest=r["dest"],
            status=Status(r["status"]), priority=r["priority"], queue=r["queue"],
            protocol=r["protocol"], backend=r["backend"], total=r["total"] or 0,
            downloaded=r["downloaded"] or 0, speed=r["speed"] or 0.0,
            connections=r["connections"], speed_limit=r["speed_limit"],
            retries=r["retries"], checksum_type=r["checksum_type"], checksum=r["checksum"],
            category=r["category"], schedule_id=r["schedule_id"], created=r["created"],
            started=r["started"], finished=r["finished"], error=r["error"],
            meta=json.loads(r["meta"] or "{}"),
            worker=r["worker"], heartbeat=r["heartbeat"] or 0.0,
        )

    def upsert_job(self, job: Job) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO jobs (id,url,filename,dest,status,priority,queue,protocol,backend,
                     total,downloaded,speed,connections,speed_limit,retries,checksum_type,checksum,
                     category,schedule_id,created,started,finished,error,meta,worker,heartbeat)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     url=excluded.url,filename=excluded.filename,dest=excluded.dest,
                     status=excluded.status,priority=excluded.priority,queue=excluded.queue,
                     protocol=excluded.protocol,backend=excluded.backend,total=excluded.total,
                     downloaded=excluded.downloaded,speed=excluded.speed,connections=excluded.connections,
                     speed_limit=excluded.speed_limit,retries=excluded.retries,
                     checksum_type=excluded.checksum_type,checksum=excluded.checksum,
                     category=excluded.category,schedule_id=excluded.schedule_id,
                     started=excluded.started,finished=excluded.finished,error=excluded.error,
                     meta=excluded.meta,worker=excluded.worker,heartbeat=excluded.heartbeat""",
                (job.id, job.url, job.filename, job.dest, job.status.value, job.priority, job.queue,
                 job.protocol, job.backend, job.total, job.downloaded, job.speed, job.connections,
                 job.speed_limit, job.retries, job.checksum_type, job.checksum, job.category,
                 job.schedule_id, job.created, job.started, job.finished, job.error,
                 json.dumps(job.meta), job.worker, job.heartbeat),
            )
            self.db.commit()

    def get_job(self, job_id: str) -> Optional[Job]:
        with self.lock:
            r = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job_from_row(r) if r else None

    def find_jobs_by_url(self, url: str) -> list:
        """Return matching jobs for `url` (exact or canonical URL key), newest first."""
        key = normalize_url_key(url)
        if not key:
            return []
        with self.lock:
            rows = self.db.execute("SELECT * FROM jobs ORDER BY created DESC").fetchall()
        out = []
        for r in rows:
            if r["url"] == url or normalize_url_key(r["url"]) == key:
                out.append(self._job_from_row(r))
        return out

    def list_jobs(self, status: Optional[str] = None, queue: Optional[str] = None) -> list:
        q = "SELECT * FROM jobs"
        conds, args = [], []
        if status:
            conds.append("status=?")
            args.append(status)
        if queue:
            conds.append("queue=?")
            args.append(queue)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY priority DESC, created ASC"
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
        return [self._job_from_row(r) for r in rows]

    def remove_job(self, job_id: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            self.db.commit()

    def claim_job(self, job_id: str, worker: str) -> bool:
        """Atomically claim a queued job or a stale job owned by another worker."""
        now = time.time()
        with self.lock:
            cur = self.db.execute(
                """UPDATE jobs SET status=?, worker=?, heartbeat=?
                   WHERE id=? AND (
                     status=?
                     OR (status=? AND worker IS NOT NULL AND worker<>?
                         AND (heartbeat IS NULL OR heartbeat < ?))
                   )""",
                (Status.ACTIVE.value, worker, now, job_id, Status.QUEUED.value,
                 Status.ACTIVE.value, worker, now - 300.0),
            )
            self.db.commit()
            return cur.rowcount > 0

    def touch_heartbeat(self, job_id: str, worker: Optional[str] = None) -> bool:
        """Refresh heartbeat for an owned active/paused job so recovery does not steal it."""
        now = time.time()
        sql = "UPDATE jobs SET heartbeat=? WHERE id=? AND status IN (?,?)"
        args: list = [now, job_id, Status.ACTIVE.value, Status.PAUSED.value]
        if worker is not None:
            sql += " AND (worker IS NULL OR worker=?)"
            args.append(worker)
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount > 0

    def update_progress(self, job_id: str, downloaded: int, total: int, speed: float,
                        worker: Optional[str] = None) -> bool:
        """Update progress/heartbeat only. Never resurrects a paused/canceled job."""
        now = time.time()
        sql = ("UPDATE jobs SET downloaded=?, total=CASE WHEN ?>0 THEN ? ELSE total END, "
               "speed=?, heartbeat=? WHERE id=? AND status=?")
        args = [downloaded, total, total, speed, now, job_id, Status.ACTIVE.value]
        if worker is not None:
            sql += " AND (worker IS NULL OR worker=?)"
            args.append(worker)
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount > 0

    def set_job_status(self, job_id: str, status: Status, *, error: Optional[str] = None,
                       clear_error: bool = False, finished: Optional[float] = None,
                       clear_finished: bool = False, speed: Optional[float] = None,
                       worker: Optional[str] = None, clear_worker: bool = False,
                       only_if: Optional[tuple] = None) -> bool:
        sets = ["status=?"]
        args: list = [status.value]
        if error is not None:
            sets.append("error=?")
            args.append(error)
        if clear_error:
            sets.append("error=NULL")
        if finished is not None:
            sets.append("finished=?")
            args.append(finished)
        if clear_finished:
            sets.append("finished=NULL")
        if speed is not None:
            sets.append("speed=?")
            args.append(speed)
        if worker is not None:
            sets.append("worker=?")
            args.append(worker)
        if clear_worker:
            sets.append("worker=NULL")
            sets.append("heartbeat=0")
        sql = f"UPDATE jobs SET {', '.join(sets)} WHERE id=?"
        args.append(job_id)
        if only_if:
            sql += " AND status IN (" + ",".join("?" for _ in only_if) + ")"
            args.extend(s.value for s in only_if)
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.rowcount > 0

    def recover_unfinished(self, worker: Optional[str] = None, stale_after: float = 300.0) -> int:
        """Move abandoned ACTIVE jobs back to QUEUED and reset speed to 0."""
        with self.lock:
            if worker is None:
                cur = self.db.execute(
                    "UPDATE jobs SET status=?, worker=NULL, heartbeat=NULL, speed=0.0 WHERE status=?",
                    (Status.QUEUED.value, Status.ACTIVE.value))
            else:
                cur = self.db.execute(
                    """UPDATE jobs SET status=?, worker=NULL, heartbeat=NULL, speed=0.0
                       WHERE status=? AND (worker IS NULL OR worker<>?)
                         AND (heartbeat IS NULL OR heartbeat < ?)""",
                    (Status.QUEUED.value, Status.ACTIVE.value, worker, time.time() - stale_after))
            self.db.commit()
            return cur.rowcount

    # ---------- queues ----------
    def upsert_queue(self, q: Queue) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO queues (name,concurrency,priority,speed_limit,default_dir,on_success,on_stop)
                   VALUES (?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET
                   concurrency=excluded.concurrency,priority=excluded.priority,speed_limit=excluded.speed_limit,
                   default_dir=excluded.default_dir,on_success=excluded.on_success,on_stop=excluded.on_stop""",
                (q.name, q.concurrency, q.priority, q.speed_limit, q.default_dir, q.on_success, q.on_stop))
            self.db.commit()

    def get_queue(self, name: str) -> Optional[Queue]:
        with self.lock:
            r = self.db.execute("SELECT * FROM queues WHERE name=?", (name,)).fetchone()
        if not r:
            return None
        return Queue(r["name"], r["concurrency"], r["priority"], r["speed_limit"],
                     r["default_dir"], r["on_success"], r["on_stop"])

    def list_queues(self) -> list:
        with self.lock:
            rows = self.db.execute("SELECT * FROM queues ORDER BY priority DESC, name").fetchall()
        return [Queue(r["name"], r["concurrency"], r["priority"], r["speed_limit"],
                      r["default_dir"], r["on_success"], r["on_stop"]) for r in rows]

    # ---------- schedules ----------
    def upsert_schedule(self, s: Schedule) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO schedules (id,target,kind,at,interval_seconds,days,start,stop,tz,enabled,queue,url,last_fired)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   target=excluded.target,kind=excluded.kind,at=excluded.at,interval_seconds=excluded.interval_seconds,
                   days=excluded.days,start=excluded.start,stop=excluded.stop,tz=excluded.tz,enabled=excluded.enabled,
                   queue=excluded.queue,url=excluded.url,last_fired=excluded.last_fired""",
                (s.id, s.target, s.kind, s.at, s.interval_seconds, json.dumps(s.days), s.start, s.stop,
                 s.tz, 1 if s.enabled else 0, s.queue, s.url, s.last_fired))
            self.db.commit()

    def list_schedules(self, enabled_only: bool = False) -> list:
        q = "SELECT * FROM schedules"
        if enabled_only:
            q += " WHERE enabled=1"
        with self.lock:
            rows = self.db.execute(q).fetchall()
        return [Schedule(r["id"], r["target"], r["kind"], r["at"], r["interval_seconds"],
                         json.loads(r["days"] or "[]"), r["start"], r["stop"], r["tz"],
                         bool(r["enabled"]), r["queue"], r["url"], r["last_fired"] or 0.0)
                for r in rows]

    def set_schedule_last_fired(self, sid: str, ts: float) -> None:
        with self.lock:
            self.db.execute("UPDATE schedules SET last_fired=? WHERE id=?", (float(ts), sid))
            self.db.commit()

    def get_schedule_last_fired(self, sid: str) -> float:
        with self.lock:
            r = self.db.execute("SELECT last_fired FROM schedules WHERE id=?", (sid,)).fetchone()
        return float(r["last_fired"] or 0.0) if r else 0.0

    def remove_schedule(self, sid: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM schedules WHERE id=?", (sid,))
            self.db.commit()

    # ---------- events ----------
    def record_event(self, ev: Event, max_rows: int = 5000) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO events (type,job_id,queue,time,data) VALUES (?,?,?,?,?)",
                (ev.type, ev.job_id, ev.queue, ev.time, json.dumps(ev.data)),
            )
            if max_rows > 0:
                self.db.execute(
                    "DELETE FROM events WHERE id <= (SELECT MAX(id) - ? FROM events)",
                    (max_rows,),
                )
            self.db.commit()

    def list_events(self, limit: int = 100) -> list:
        with self.lock:
            rows = self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ---------- job/queue/schedule helpers & settings ----------
    def update_job_fields(self, job_id: str, **fields) -> bool:
        allowed = {
            "url", "priority", "queue", "connections", "speed_limit",
            "backend", "category", "filename", "dest",
            "total", "downloaded", "speed", "started", "finished",
            "error", "meta", "worker", "heartbeat",
        }
        sets, args = [], []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                args.append(json.dumps(v) if k == "meta" and not isinstance(v, str) else v)
        if not sets:
            return False
        args.append(job_id)
        with self.lock:
            cur = self.db.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", args)
            self.db.commit()
            return cur.rowcount > 0

    def remove_queue(self, name: str) -> bool:
        if not name or name == "default":
            return False
        with self.lock:
            self.db.execute("UPDATE jobs SET queue='default' WHERE queue=?", (name,))
            cur = self.db.execute("DELETE FROM queues WHERE name=?", (name,))
            self.db.commit()
            return cur.rowcount > 0

    def set_schedule_enabled(self, sid: str, enabled: bool) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE schedules SET enabled=? WHERE id=?", (1 if enabled else 0, sid))
            self.db.commit()
            return cur.rowcount > 0

    def get_setting(self, key: str, default=None):
        with self.lock:
            r = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if not r or r["value"] is None:
            return default
        try:
            return json.loads(r["value"])
        except Exception:
            return default

    def set_setting(self, key: str, value) -> None:
        with self.lock:
            self.db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )
            self.db.commit()

    def bump_settings_rev(self) -> int:
        with self.lock:
            cur = self.get_setting("_settings_rev", 0)
            nxt = (int(cur) if isinstance(cur, (int, float)) else 0) + 1
            self.set_setting("_settings_rev", nxt)
            return nxt

    def list_settings(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT key, value FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value"])
            except Exception:
                pass
        return out
