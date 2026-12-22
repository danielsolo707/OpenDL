"""SQLite persistence for jobs, queues, schedules, events."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Optional
from urllib.parse import unquote, urlparse, urlunparse
from urllib.request import url2pathname

from .fsutil import secure_file_permissions
from .model import Event, Job, Queue, Schedule, Status
from .net import redact_url, url_has_credentials
from .secrets import SecretBox, is_encrypted


def file_uri_to_path(uri: str) -> str:
    """Convert a `file://` URI (standard RFC 8089 or legacy `file://C:\\...`) to a local path."""
    raw = (uri or "").strip()
    p = urlparse(raw)
    if p.scheme.lower() != "file":
        return raw
    netloc = unquote(p.netloc or "")
    path_part = unquote(p.path or "")
    # Handle legacy non-RFC URIs like `file://C:\foo\bar` or `file://C:/foo/bar`
    if len(netloc) >= 2 and netloc[0].isalpha() and netloc[1] == ":":
        joined = netloc + path_part
        return os.path.normpath(joined)
    raw_p = url2pathname(p.path or "")
    if netloc and netloc.lower() != "localhost":
        return "//" + netloc + raw_p
    return raw_p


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
    if scheme == "file":
        raw_p = file_uri_to_path(raw)
        if raw_p:
            return "file://" + os.path.normcase(os.path.abspath(raw_p))
    return raw

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, url TEXT, filename TEXT, dest TEXT, status TEXT,
  priority INTEGER, queue TEXT, protocol TEXT, backend TEXT, total INTEGER,
  downloaded INTEGER, speed REAL, connections INTEGER, speed_limit INTEGER,
  retries INTEGER, checksum_type TEXT, checksum TEXT, category TEXT,
  schedule_id TEXT, created REAL, started REAL, finished REAL, error TEXT, meta TEXT,
  worker TEXT, heartbeat REAL, origin_policy TEXT
);
CREATE TABLE IF NOT EXISTS queues (
  name TEXT PRIMARY KEY, concurrency INTEGER, priority INTEGER, speed_limit INTEGER,
  default_dir TEXT, on_success TEXT, on_stop TEXT
);
CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY, target TEXT, kind TEXT, at TEXT, interval_seconds INTEGER,
  days TEXT, start TEXT, stop TEXT, tz TEXT, enabled INTEGER, queue TEXT, url TEXT,
  last_fired REAL, origin_policy TEXT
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
        if path and path != ":memory:" and not path.startswith("file::memory:"):
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", mode=0o700, exist_ok=True)
        self._secrets = SecretBox.for_db(path)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        try:
            with self.lock:
                try:
                    self.db.execute("PRAGMA secure_delete=ON")
                    self.db.execute("PRAGMA journal_mode=WAL")
                    self.db.execute("PRAGMA busy_timeout=30000")
                    self.db.execute("PRAGMA synchronous=NORMAL")
                except sqlite3.Error:
                    pass
                self.db.executescript(SCHEMA)
                migrated_secrets = self._migrate()
                self.db.commit()
                if migrated_secrets:
                    self._scrub_db_plaintext()
        except Exception:
            try:
                self.db.rollback()
            except Exception:
                pass
            try:
                self.db.close()
            except Exception:
                pass
            raise
        self._secure_db_files()

    def _secure_db_files(self) -> None:
        if not self.path or self.path == ":memory:" or self.path.startswith("file::memory:"):
            return
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                secure_file_permissions(p)

    def _scrub_db_plaintext(self) -> None:
        """Checkpoint WAL and VACUUM so migrated plaintext secrets cannot linger in free pages."""
        if not self.path or self.path == ":memory:" or self.path.startswith("file::memory:"):
            return
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.db.execute("VACUUM")
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass

    def _encrypt_setting_value(self, key: str, value):
        if key == "domain_auth" and isinstance(value, dict):
            out = {}
            for dom, cfg in value.items():
                if not isinstance(cfg, dict):
                    out[dom] = cfg
                    continue
                d_key = str(dom).strip().lower()
                enc_cfg = dict(cfg)
                for field in ("password", "cookie"):
                    raw_val = enc_cfg.get(field)
                    if isinstance(raw_val, str) and raw_val and not is_encrypted(raw_val):
                        enc_cfg[field] = self._secrets.encrypt_str(raw_val, aad=f"domain_auth:{d_key}:{field}")
                if isinstance(enc_cfg.get("headers"), dict):
                    enc_hdrs = {}
                    for hk, hv in enc_cfg["headers"].items():
                        if isinstance(hv, str) and hv and not is_encrypted(hv):
                            enc_hdrs[hk] = self._secrets.encrypt_str(hv, aad=f"domain_auth:{d_key}:hdr:{hk.lower()}")
                        else:
                            enc_hdrs[hk] = hv
                    enc_cfg["headers"] = enc_hdrs
                out[dom] = enc_cfg
            return out
        if key == "proxy_url" and isinstance(value, str) and value.strip():
            if not is_encrypted(value) and url_has_credentials(value):
                return self._secrets.encrypt_str(value.strip(), aad="setting:proxy_url")
        return value

    def _decrypt_setting_value(self, key: str, value):
        if key == "domain_auth" and isinstance(value, dict):
            out = {}
            for dom, cfg in value.items():
                if not isinstance(cfg, dict):
                    out[dom] = cfg
                    continue
                d_key = str(dom).strip().lower()
                dec_cfg = dict(cfg)
                for field in ("password", "cookie"):
                    raw_val = dec_cfg.get(field)
                    if is_encrypted(raw_val):
                        dec_cfg[field] = self._secrets.decrypt_str(raw_val, aad=f"domain_auth:{d_key}:{field}")
                if isinstance(dec_cfg.get("headers"), dict):
                    dec_hdrs = {}
                    for hk, hv in dec_cfg["headers"].items():
                        if is_encrypted(hv):
                            dec_hdrs[hk] = self._secrets.decrypt_str(hv, aad=f"domain_auth:{d_key}:hdr:{hk.lower()}")
                        else:
                            dec_hdrs[hk] = hv
                    dec_cfg["headers"] = dec_hdrs
                out[dom] = dec_cfg
            return out
        if key == "proxy_url" and isinstance(value, str) and is_encrypted(value):
            return self._secrets.decrypt_str(value, aad="setting:proxy_url")
        return value

    def _redact_setting_value(self, key: str, value):
        if key == "domain_auth" and isinstance(value, dict):
            safe = {}
            for dom, cfg in value.items():
                if not isinstance(cfg, dict):
                    continue
                safe[dom] = {
                    "username": cfg.get("username"),
                    "has_password": bool(cfg.get("password")),
                    "has_cookie": bool(cfg.get("cookie")),
                    "insecure_tls": bool(cfg.get("insecure_tls")),
                }
            return safe
        if key == "proxy_url" and isinstance(value, str):
            try:
                dec = self._decrypt_setting_value(key, value)
            except Exception:
                return "***"
            return redact_url(dec)
        return value

    def _migrate_plaintext_secrets(self) -> bool:
        """Encrypt any legacy plaintext secrets found in SQLite settings."""
        migrated = False
        for key in ("domain_auth", "proxy_url"):
            r = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            if not r or r["value"] is None:
                continue
            try:
                raw_val = json.loads(r["value"])
            except Exception:
                continue
            enc_val = self._encrypt_setting_value(key, raw_val)
            enc_json = json.dumps(enc_val)
            if enc_json != r["value"]:
                self.db.execute("UPDATE settings SET value=? WHERE key=?", (enc_json, key))
                migrated = True
        return migrated

    def _migrate(self) -> bool:
        """Add columns introduced after the first schema version (idempotent)."""
        def cols(table: str) -> set:
            return {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}

        job_cols = cols("jobs")
        if "worker" not in job_cols:
            self.db.execute("ALTER TABLE jobs ADD COLUMN worker TEXT")
        if "heartbeat" not in job_cols:
            self.db.execute("ALTER TABLE jobs ADD COLUMN heartbeat REAL")
        if "origin_policy" not in job_cols:
            self.db.execute("ALTER TABLE jobs ADD COLUMN origin_policy TEXT")
        sch_cols = cols("schedules")
        if "last_fired" not in sch_cols:
            self.db.execute("ALTER TABLE schedules ADD COLUMN last_fired REAL")
        if "origin_policy" not in sch_cols:
            self.db.execute("ALTER TABLE schedules ADD COLUMN origin_policy TEXT")
        return self._migrate_plaintext_secrets()

    def close(self):
        with self.lock:
            self.db.close()

    # ---------- jobs ----------
    def _job_from_row(self, r) -> Job:
        raw_pol = r["origin_policy"] if "origin_policy" in r.keys() else None
        pol = None
        if raw_pol:
            try:
                parsed = json.loads(raw_pol)
                if isinstance(parsed, dict):
                    pol = parsed
            except Exception:
                pol = None
        raw_meta = json.loads(r["meta"] or "{}")
        if isinstance(raw_meta, dict) and is_encrypted(raw_meta.get("cookie")):
            try:
                raw_meta["cookie"] = self._secrets.decrypt_str(raw_meta["cookie"], aad=f"job:{r['id']}:cookie")
            except Exception:
                raw_meta.pop("cookie", None)
        return Job(
            id=r["id"], url=r["url"], filename=r["filename"], dest=r["dest"],
            status=Status(r["status"]), priority=r["priority"], queue=r["queue"],
            protocol=r["protocol"], backend=r["backend"], total=r["total"] or 0,
            downloaded=r["downloaded"] or 0, speed=r["speed"] or 0.0,
            connections=r["connections"], speed_limit=r["speed_limit"],
            retries=r["retries"], checksum_type=r["checksum_type"], checksum=r["checksum"],
            category=r["category"], schedule_id=r["schedule_id"], created=r["created"],
            started=r["started"], finished=r["finished"], error=r["error"],
            meta=raw_meta,
            worker=r["worker"], heartbeat=r["heartbeat"] or 0.0,
            origin_policy=pol,
        )

    def upsert_job(self, job: Job) -> None:
        pol_json = json.dumps(job.origin_policy) if isinstance(job.origin_policy, dict) and job.origin_policy else None
        meta_to_store = dict(job.meta) if isinstance(job.meta, dict) else {}
        raw_ck = meta_to_store.get("cookie")
        if isinstance(raw_ck, str) and raw_ck and not is_encrypted(raw_ck):
            meta_to_store["cookie"] = self._secrets.encrypt_str(raw_ck, aad=f"job:{job.id}:cookie")
        with self.lock:
            self.db.execute(
                """INSERT INTO jobs (id,url,filename,dest,status,priority,queue,protocol,backend,
                     total,downloaded,speed,connections,speed_limit,retries,checksum_type,checksum,
                     category,schedule_id,created,started,finished,error,meta,worker,heartbeat,origin_policy)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     url=excluded.url,filename=excluded.filename,dest=excluded.dest,
                     status=excluded.status,priority=excluded.priority,queue=excluded.queue,
                     protocol=excluded.protocol,backend=excluded.backend,total=excluded.total,
                     downloaded=excluded.downloaded,speed=excluded.speed,connections=excluded.connections,
                     speed_limit=excluded.speed_limit,retries=excluded.retries,
                     checksum_type=excluded.checksum_type,checksum=excluded.checksum,
                     category=excluded.category,schedule_id=excluded.schedule_id,
                     started=excluded.started,finished=excluded.finished,error=excluded.error,
                     meta=excluded.meta,worker=excluded.worker,heartbeat=excluded.heartbeat,
                     origin_policy=COALESCE(jobs.origin_policy, excluded.origin_policy)""",
                (job.id, job.url, job.filename, job.dest, job.status.value, job.priority, job.queue,
                 job.protocol, job.backend, job.total, job.downloaded, job.speed, job.connections,
                 job.speed_limit, job.retries, job.checksum_type, job.checksum, job.category,
                 job.schedule_id, job.created, job.started, job.finished, job.error,
                 json.dumps(meta_to_store), job.worker, job.heartbeat, pol_json),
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
            rows = self.db.execute("SELECT * FROM jobs ORDER BY created DESC, rowid DESC").fetchall()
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
        q += " ORDER BY priority DESC, created ASC, rowid ASC"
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
        pol_json = json.dumps(s.origin_policy) if isinstance(s.origin_policy, dict) and s.origin_policy else None
        with self.lock:
            self.db.execute(
                """INSERT INTO schedules (id,target,kind,at,interval_seconds,days,start,stop,tz,enabled,queue,url,last_fired,origin_policy)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                   target=excluded.target,kind=excluded.kind,at=excluded.at,interval_seconds=excluded.interval_seconds,
                   days=excluded.days,start=excluded.start,stop=excluded.stop,tz=excluded.tz,enabled=excluded.enabled,
                   queue=excluded.queue,url=excluded.url,last_fired=excluded.last_fired,
                   origin_policy=COALESCE(schedules.origin_policy, excluded.origin_policy)""",
                (s.id, s.target, s.kind, s.at, s.interval_seconds, json.dumps(s.days), s.start, s.stop,
                 s.tz, 1 if s.enabled else 0, s.queue, s.url, s.last_fired, pol_json))
            self.db.commit()

    def list_schedules(self, enabled_only: bool = False) -> list:
        q = "SELECT * FROM schedules"
        if enabled_only:
            q += " WHERE enabled=1"
        with self.lock:
            rows = self.db.execute(q).fetchall()
        out = []
        for r in rows:
            raw_pol = r["origin_policy"] if "origin_policy" in r.keys() else None
            pol = None
            if raw_pol:
                try:
                    parsed = json.loads(raw_pol)
                    if isinstance(parsed, dict):
                        pol = parsed
                except Exception:
                    pol = None
            out.append(Schedule(
                r["id"], r["target"], r["kind"], r["at"], r["interval_seconds"],
                json.loads(r["days"] or "[]"), r["start"], r["stop"], r["tz"],
                bool(r["enabled"]), r["queue"], r["url"], r["last_fired"] or 0.0, pol,
            ))
        return out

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
            raw = json.loads(r["value"])
            return self._decrypt_setting_value(key, raw)
        except Exception:
            return default

    def set_setting(self, key: str, value) -> None:
        stored = self._encrypt_setting_value(key, value)
        with self.lock:
            self.db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(stored)),
            )
            self.db.commit()

    def bump_settings_rev(self) -> int:
        with self.lock:
            self.db.execute(
                """INSERT INTO settings (key, value) VALUES ('_settings_rev', '1')
                   ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"""
            )
            r = self.db.execute("SELECT value FROM settings WHERE key='_settings_rev'").fetchone()
            self.db.commit()
            try:
                return int(r["value"]) if r else 1
            except (TypeError, ValueError):
                return 1

    def list_settings(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT key, value FROM settings").fetchall()
        out = {}
        for r in rows:
            try:
                raw = json.loads(r["value"])
                out[r["key"]] = self._redact_setting_value(r["key"], raw)
            except Exception:
                pass
        return out
