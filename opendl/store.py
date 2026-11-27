"""SQLite persistence for jobs, queues, schedules, events."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Optional

from .model import Job, Queue, Schedule, Status, Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, url TEXT, filename TEXT, dest TEXT, status TEXT,
  priority INTEGER, queue TEXT, protocol TEXT, backend TEXT, total INTEGER,
  downloaded INTEGER, speed REAL, connections INTEGER, speed_limit INTEGER,
  retries INTEGER, checksum_type TEXT, checksum TEXT, category TEXT,
  schedule_id TEXT, created REAL, started REAL, finished REAL, error TEXT, meta TEXT
);
CREATE TABLE IF NOT EXISTS queues (
  name TEXT PRIMARY KEY, concurrency INTEGER, priority INTEGER, speed_limit INTEGER,
  default_dir TEXT, on_success TEXT, on_stop TEXT
);
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY, target TEXT, kind TEXT, at TEXT, interval_seconds INTEGER,
  days TEXT, start TEXT, stop TEXT, tz TEXT, enabled INTEGER, queue TEXT, url TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT, job_id TEXT, queue TEXT, time REAL, data TEXT
);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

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
        )

    def upsert_job(self, job: Job) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO jobs (id,url,filename,dest,status,priority,queue,protocol,backend,
                     total,downloaded,speed,connections,speed_limit,retries,checksum_type,checksum,
                     category,schedule_id,created,started,finished,error,meta)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     url=excluded.url,filename=excluded.filename,dest=excluded.dest,
                     status=excluded.status,priority=excluded.priority,queue=excluded.queue,
                     protocol=excluded.protocol,backend=excluded.backend,total=excluded.total,
                     downloaded=excluded.downloaded,speed=excluded.speed,connections=excluded.connections,
                     speed_limit=excluded.speed_limit,retries=excluded.retries,
                     checksum_type=excluded.checksum_type,checksum=excluded.checksum,
                     category=excluded.category,schedule_id=excluded.schedule_id,
                     started=excluded.started,finished=excluded.finished,error=excluded.error,meta=excluded.meta""",
                (job.id, job.url, job.filename, job.dest, job.status.value, job.priority, job.queue,
                 job.protocol, job.backend, job.total, job.downloaded, job.speed, job.connections,
                 job.speed_limit, job.retries, job.checksum_type, job.checksum, job.category,
                 job.schedule_id, job.created, job.started, job.finished, job.error,
                 json.dumps(job.meta)),
            )
            self.db.commit()

    def get_job(self, job_id: str) -> Optional[Job]:
        with self.lock:
            r = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job_from_row(r) if r else None

    def list_jobs(self, status: Optional[str] = None, queue: Optional[str] = None) -> list:
        q = "SELECT * FROM jobs"
        conds, args = [], []
        if status:
            conds.append("status=?"); args.append(status)
        if queue:
            conds.append("queue=?"); args.append(queue)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY priority DESC, created ASC"
        with self.lock:
            rows = self.db.execute(q, args).fetchall()
        return [self._job_from_row(r) for r in rows]

    def remove_job(self, job_id: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,)); self.db.commit()

    def recover_unfinished(self) -> int:
        """On restart, move ACTIVE jobs back to QUEUED. Returns count."""
        with self.lock:
            cur = self.db.execute("UPDATE jobs SET status=? WHERE status=?",
                                  (Status.QUEUED.value, Status.ACTIVE.value))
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

    def list_queues(self) -> list:
        with self.lock:
            rows = self.db.execute("SELECT * FROM queues ORDER BY priority DESC, name").fetchall()
        return [Queue(r["name"], r["concurrency"], r["priority"], r["speed_limit"],
                      r["default_dir"], r["on_success"], r["on_stop"]) for r in rows]

    # ---------- schedules ----------
    def upsert_schedule(self, s: Schedule) -> None:
        with self.lock:
            self.db.execute(
                """INSERT INTO schedules (id,target,kind,at,interval_seconds,days,start,stop,tz,enabled,queue,url)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   target=excluded.target,kind=excluded.kind,at=excluded.at,interval_seconds=excluded.interval_seconds,
                   days=excluded.days,start=excluded.start,stop=excluded.stop,tz=excluded.tz,enabled=excluded.enabled,
                   queue=excluded.queue,url=excluded.url""",
                (s.id, s.target, s.kind, s.at, s.interval_seconds, json.dumps(s.days), s.start, s.stop,
                 s.tz, 1 if s.enabled else 0, s.queue, s.url))
            self.db.commit()

    def list_schedules(self, enabled_only: bool = False) -> list:
        q = "SELECT * FROM schedules"
        if enabled_only:
            q += " WHERE enabled=1"
        with self.lock:
            rows = self.db.execute(q).fetchall()
        return [Schedule(r["id"], r["target"], r["kind"], r["at"], r["interval_seconds"],
                         json.loads(r["days"] or "[]"), r["start"], r["stop"], r["tz"],
                         bool(r["enabled"]), r["queue"], r["url"]) for r in rows]

    def remove_schedule(self, sid: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM schedules WHERE id=?", (sid,)); self.db.commit()

    # ---------- events ----------
    def record_event(self, ev: Event) -> None:
        with self.lock:
            self.db.execute("INSERT INTO events (type,job_id,queue,time,data) VALUES (?,?,?,?,?)",
                            (ev.type, ev.job_id, ev.queue, ev.time, json.dumps(ev.data)))
            self.db.commit()

    def list_events(self, limit: int = 100) -> list:
        with self.lock:
            rows = self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
