"""DownloadManager: queue, concurrency, pause/resume/cancel, scheduling, hooks, categorization."""
from __future__ import annotations

import os
import shutil
import threading
import time
from typing import Optional

from .categorize import categorize, category_dir
from .engine.http import HttpEngine, DownloadError
from .hooks import run_hook
from .model import Event, Job, Queue, Schedule, Status
from .probe import probe, sanitize_filename, detect_protocol
from .scheduler import Scheduler
from .store import Store

# protocols handled by pure-python core
CORE_PROTOCOLS = {"http", "https", "file"}


def aria2c_available() -> bool:
    return shutil.which("aria2c") is not None


def ytdlp_available() -> bool:
    return shutil.which("yt-dlp") is not None or shutil.which("youtube-dl") is not None


class DownloadManager:
    def __init__(
        self,
        download_dir: str = ".",
        db_path: Optional[str] = None,
        max_concurrent: int = 4,
        default_connections: int = 4,
        backend: str = "auto",
        speed_limit: int = 0,
        auto_categorize: bool = True,
        on_event=None,
        redirect_guard=None,
    ):
        self.download_dir = os.path.abspath(download_dir)
        os.makedirs(self.download_dir, exist_ok=True)
        self.db_path = db_path or os.path.join(self.download_dir, "opendl.db")
        self.store = Store(self.db_path)
        self.max_concurrent = max(1, int(max_concurrent))
        self.default_connections = max(1, int(default_connections))
        self.backend = backend
        self.speed_limit = speed_limit
        self.auto_categorize = auto_categorize
        self.on_event = on_event
        self.redirect_guard = redirect_guard

        self._lock = threading.RLock()
        self._active: set = set()
        self._pause_flags: dict = {}
        self._stop_flags: dict = {}
        self._global_stop = threading.Event()
        self._dispatcher: Optional[threading.Thread] = None
        self._scheduler: Optional[Scheduler] = None
        self._started = False

        # default queue
        if not any(q.name == "default" for q in self.store.list_queues()):
            self.store.upsert_queue(Queue(name="default", concurrency=self.max_concurrent))

    # ---------------- events ----------------
    def _emit(self, type_: str, job: Optional[Job] = None, queue: Optional[str] = None, data: Optional[dict] = None):
        ev = Event(type=type_, job_id=job.id if job else None,
                   queue=queue or (job.queue if job else None), data=data or {})
        try:
            self.store.record_event(ev)
        except Exception:
            pass
        if self.on_event:
            try:
                self.on_event(ev)
            except Exception:
                pass

    # ---------------- queues ----------------
    def add_queue(self, q: Queue) -> Queue:
        self.store.upsert_queue(q); return q

    def list_queues(self) -> list:
        return self.store.list_queues()

    # ---------------- schedules ----------------
    def add_schedule(self, s: Schedule) -> Schedule:
        self.store.upsert_schedule(s); return s

    def list_schedules(self) -> list:
        return self.store.list_schedules()

    def remove_schedule(self, sid: str) -> None:
        self.store.remove_schedule(sid)

    def _on_schedule(self, sched: Schedule):
        # fire: resume queue / start queued, or add scheduled URL
        if sched.url:
            self.add(sched.url, queue=sched.queue)
        else:
            target = sched.target
            for job in self.store.list_jobs(status=Status.PAUSED.value):
                if target in (job.id, job.queue):
                    self.resume(job.id)
            for job in self.store.list_jobs(status=Status.QUEUED.value, queue=target):
                pass  # already queued
        self._emit("schedule.fired", queue=sched.queue, data=sched.to_dict())

    # ---------------- add ----------------
    def add(
        self,
        url: str,
        *,
        filename: Optional[str] = None,
        dest_dir: Optional[str] = None,
        queue: str = "default",
        priority: int = 0,
        connections: Optional[int] = None,
        speed_limit: int = 0,
        backend: Optional[str] = None,
        checksum: Optional[str] = None,
        checksum_type: str = "sha256",
        retries: int = 3,
        category: Optional[str] = None,
        schedule_id: Optional[str] = None,
        meta: Optional[dict] = None,
        mirrors: Optional[list] = None,
    ) -> Job:
        protocol = detect_protocol(url)
        # local file
        if protocol == "file" or os.path.exists(url):
            return self._add_local_file(url, filename=filename, dest_dir=dest_dir, queue=queue,
                                        priority=priority, category=category)
        info_filename = filename
        size = 0
        if protocol in CORE_PROTOCOLS:
            try:
                info = probe(url, timeout=20, redirect_guard=self.redirect_guard)
                if not info_filename:
                    info_filename = info.filename
                size = max(0, info.size)
            except Exception:
                pass
        if not info_filename:
            info_filename = sanitize_filename(url.rstrip("/").rsplit("/", 1)[-1] or "download")
        info_filename = sanitize_filename(info_filename)

        cat = category or (categorize(info_filename) if self.auto_categorize else None)
        base_dir = dest_dir or self.download_dir
        if self.auto_categorize and cat and not dest_dir:
            out_dir = category_dir(cat, base_dir)
        else:
            out_dir = base_dir
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, info_filename)

        job = Job(
            url=url, filename=info_filename, dest=dest, status=Status.QUEUED, priority=priority,
            queue=queue or "default", protocol=protocol, backend=backend or self.backend,
            total=size, connections=connections or self.default_connections,
            speed_limit=speed_limit, retries=retries, checksum_type=checksum_type,
            checksum=checksum, category=cat, schedule_id=schedule_id,
                    meta={**(meta or {}), **({"mirrors": mirrors} if mirrors else {})},
        )
        self.store.upsert_job(job)
        self._emit("job.queued", job)
        return job

    def _add_local_file(self, src, *, filename=None, dest_dir=None, queue="default", priority=0, category=None):
        src = src.replace("file://", "", 1)
        src = os.path.abspath(src)
        name = sanitize_filename(filename or os.path.basename(src))
        cat = category or (categorize(name) if self.auto_categorize else None)
        base = dest_dir or self.download_dir
        out_dir = category_dir(cat, base) if (self.auto_categorize and cat and not dest_dir) else base
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, name)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.copy2(src, dest)
        job = Job(url="file://" + src, filename=name, dest=dest, status=Status.COMPLETED,
                  priority=priority, queue=queue, protocol="file", backend="file",
                  total=os.path.getsize(dest), downloaded=os.path.getsize(dest), category=cat,
                  finished=time.time())
        self.store.upsert_job(job); self._emit("job.completed", job); return job

    def add_batch(self, urls: list, **kw) -> list:
        return [self.add(u, **kw) for u in urls if u and u.strip() and not u.strip().startswith("#")]

    # ---------------- lifecycle ----------------
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._global_stop.clear()
            recovered = self.store.recover_unfinished()
            if recovered:
                self._emit("recovered", data={"count": recovered})
            self._dispatcher = threading.Thread(target=self._loop, daemon=True)
            self._dispatcher.start()
            self._scheduler = Scheduler(
                get_schedules=lambda: self.store.list_schedules(enabled_only=True),
                on_fire=self._on_schedule, tick=5.0)
            self._scheduler.start()

    def stop(self) -> None:
        with self._lock:
            self._started = False
        self._global_stop.set()
        # cancel active
        with self._lock:
            ids = list(self._active)
        for jid in ids:
            ev = self._stop_flags.get(jid)
            if ev:
                ev.set()
        if self._scheduler:
            self._scheduler.stop()
        if self._dispatcher:
            self._dispatcher.join(timeout=5)
        # join active
        end = time.time() + 10
        while time.time() < end:
            with self._lock:
                if not self._active:
                    break
            time.sleep(0.1)

    def _loop(self) -> None:
        while not self._global_stop.is_set():
            try:
                self._dispatch()
            except Exception:
                pass
            self._global_stop.wait(0.2)

    def _queue_concurrency(self, name: str) -> int:
        for q in self.store.list_queues():
            if q.name == name:
                return max(1, q.concurrency)
        return self.max_concurrent

    def _dispatch(self) -> None:
        with self._lock:
            active = len(self._active)
            limit = self.max_concurrent
            queued = [j for j in self.store.list_jobs(status=Status.QUEUED.value)
                      if j.id not in self._active]
        # global concurrency
        for job in queued:
            with self._lock:
                if len(self._active) >= limit:
                    break
                if job.id in self._active:
                    continue
                # per-queue concurrency
                in_q = sum(1 for jid in self._active
                           if (self.store.get_job(jid) or Job(url="", queue=job.queue)).queue == job.queue)
                if in_q >= self._queue_concurrency(job.queue):
                    continue
                self._active.add(job.id)
            t = threading.Thread(target=self._run_job, args=(job.id,), daemon=True)
            t.start()

    # ---------------- run ----------------
    def _pick_engine(self, job: Job):
        backend = (job.backend or "auto").lower()
        if backend == "auto":
            if job.protocol in CORE_PROTOCOLS:
                backend = "http"
            elif aria2c_available():
                backend = "aria2"
            else:
                backend = "http"
        if backend in ("http", "native"):
            return HttpEngine()
        if backend == "aria2":
            from .engine.aria2 import Aria2Engine
            return Aria2Engine()
        if backend in ("ytdlp", "yt-dlp"):
            from .engine.ytdlp import YtDlpEngine
            return YtDlpEngine()
        return HttpEngine()

    def _run_job(self, job_id: str) -> None:
        pause = threading.Event()  # set == paused
        stop = threading.Event()   # set == cancel
        with self._lock:
            self._pause_flags[job_id] = pause
            self._stop_flags[job_id] = stop
        try:
            job = self.store.get_job(job_id)
            if not job:
                return
            job.status = Status.ACTIVE
            job.started = time.time()
            job.error = None
            self.store.upsert_job(job)
            self._emit("job.started", job)

            engine = self._pick_engine(job)
            t0 = time.time()
            last = {"t": t0, "n": job.downloaded}

            def progress(downloaded, total):
                now = time.time()
                job.downloaded = downloaded
                if total:
                    job.total = total
                dt = now - last["t"]
                if dt >= 0.5:
                    job.speed = (downloaded - last["n"]) / dt if dt > 0 else 0.0
                    last["t"] = now; last["n"] = downloaded
                    try:
                        self.store.upsert_job(job)
                    except Exception:
                        pass

            mirrors = job.meta.get("mirrors", []) if isinstance(job.meta, dict) else []
            kw = dict(
                connections=job.connections,
                speed_limit=job.speed_limit or self.speed_limit,
                retries=job.retries,
                progress=progress,
                stop_event=stop,
                pause_event=pause,
                checksum_type=job.checksum_type,
                checksum=job.checksum,
                redirect_guard=self.redirect_guard,
            )
            if mirrors and engine.name == "http":
                from .extras import download_with_mirrors
                download_with_mirrors(engine, [job.url, *mirrors], job.dest, **kw)
            else:
                engine.download(job.url, job.dest, **kw)
            job = self.store.get_job(job_id) or job
            job.status = Status.COMPLETED
            job.finished = time.time()
            job.speed = 0.0
            job.error = None
            if os.path.exists(job.dest):
                job.downloaded = os.path.getsize(job.dest)
                if not job.total:
                    job.total = job.downloaded
            self.store.upsert_job(job)
            self._emit("job.completed", job)
            self._run_queue_events(job.queue, "on_success", job)
        except Exception as e:  # noqa
            job = self.store.get_job(job_id)
            if job:
                if stop.is_set():
                    job.status = Status.CANCELED
                    job.error = "canceled"
                    self._emit("job.canceled", job)
                else:
                    job.status = Status.FAILED
                    job.error = str(e)
                    self._emit("job.failed", job, data={"error": str(e)})
                job.finished = time.time(); job.speed = 0.0
                self.store.upsert_job(job)
                self._run_queue_events(job.queue, "on_stop", job)
        finally:
            with self._lock:
                self._active.discard(job_id)
                self._pause_flags.pop(job_id, None)
                self._stop_flags.pop(job_id, None)
            self._maybe_queue_empty(job_id)

    def _run_queue_events(self, queue_name: str, kind: str, job: Job):
        for q in self.store.list_queues():
            if q.name == queue_name:
                cmd = q.on_success if kind == "on_success" else q.on_stop
                if cmd:
                    run_hook(cmd, env_extra={
                        "OPENDL_QUEUE": q.name, "OPENDL_JOB_ID": job.id,
                        "OPENDL_STATUS": job.status.value, "OPENDL_URL": job.url,
                        "OPENDL_DEST": job.dest or "",
                    }, cwd=os.path.dirname(job.dest or "") or self.download_dir)

    def _maybe_queue_empty(self, job_id: str):
        with self._lock:
            active = len(self._active)
        if active == 0 and not self.store.list_jobs(status=Status.QUEUED.value):
            self._emit("queue.empty", data={})

    # ---------------- controls ----------------
    def get(self, job_id: str) -> Optional[Job]:
        return self.store.get_job(job_id)

    def list(self, status: Optional[str] = None, queue: Optional[str] = None) -> list:
        return self.store.list_jobs(status=status, queue=queue)

    def pause(self, job_id: str) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        ev = self._pause_flags.get(job_id)
        if ev:
            ev.set()
        job.status = Status.PAUSED
        self.store.upsert_job(job); self._emit("job.paused", job); return True

    def resume(self, job_id: str) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        ev = self._pause_flags.get(job_id)
        if ev:
            ev.clear()
        # paused active job continues; paused-inactive requeues
        if job_id not in self._active:
            job.status = Status.QUEUED
            self.store.upsert_job(job); self._emit("job.resumed", job)
        else:
            job.status = Status.ACTIVE
            self.store.upsert_job(job); self._emit("job.resumed", job)
        return True

    def cancel(self, job_id: str) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        ev = self._stop_flags.get(job_id)
        if ev:
            ev.set()
        pause = self._pause_flags.get(job_id)
        if pause:
            pause.clear()  # unblock
        if job_id not in self._active:
            job.status = Status.CANCELED; job.finished = time.time()
            self.store.upsert_job(job); self._emit("job.canceled", job)
        return True

    def remove(self, job_id: str, purge: bool = False) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        self.cancel(job_id)
        if purge and job.dest and os.path.exists(job.dest):
            try:
                os.remove(job.dest)
            except OSError:
                pass
        # remove partial artifacts
        for suffix in (".part", ".opendl", ".opendl-parts"):
            p = (job.dest or "") + suffix
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.store.remove_job(job_id); return True

    def set_limit(self, job_id: str, bytes_per_sec: int) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        job.speed_limit = max(0, int(bytes_per_sec)); self.store.upsert_job(job); return True

    def refresh(self, job_id: str, new_url: Optional[str] = None) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        if new_url:
            job.url = new_url
        if job.status in (Status.FAILED, Status.PAUSED, Status.CANCELED):
            job.status = Status.QUEUED; job.error = None
            self.store.upsert_job(job); self._emit("job.refreshed", job); return True
        self.store.upsert_job(job); return True

    def wait(self, job_ids: Optional[list] = None, timeout: Optional[float] = None) -> bool:
        """Block until given jobs (or all) finish. Returns True if all completed."""
        end = None if timeout is None else time.time() + timeout
        ids = set(job_ids) if job_ids else None
        while True:
            jobs = self.store.list_jobs()
            if ids is not None:
                jobs = [j for j in jobs if j.id in ids]
            pending = [j for j in jobs if j.status in (Status.QUEUED, Status.ACTIVE, Status.PAUSED)]
            if not pending:
                final = [j for j in jobs if ids is None or j.id in ids]
                return all(j.status == Status.COMPLETED for j in final)
            if end is not None and time.time() > end:
                return False
            time.sleep(0.1)

    # ---------------- standalone fetch (no daemon) ----------------
    def fetch(self, url: str, dest_dir: Optional[str] = None, **kw) -> str:
        job = self.add(url, dest_dir=dest_dir, **kw)
        # local file: already completed + copied by _add_local_file
        if job.status == Status.COMPLETED and job.dest and os.path.exists(job.dest):
            return job.dest
        self._active.add(job.id)
        try:
            self._run_job(job.id)
        finally:
            self._active.discard(job.id)
        job = self.store.get_job(job.id)
        if job and job.status == Status.COMPLETED and job.dest:
            return job.dest
        raise DownloadError((job.error if job else "fetch failed") or "fetch failed")

    def stats(self) -> dict:
        jobs = self.store.list_jobs()
        return {
            "total": len(jobs),
            "active": sum(1 for j in jobs if j.status == Status.ACTIVE),
            "queued": sum(1 for j in jobs if j.status == Status.QUEUED),
            "completed": sum(1 for j in jobs if j.status == Status.COMPLETED),
            "failed": sum(1 for j in jobs if j.status == Status.FAILED),
            "canceled": sum(1 for j in jobs if j.status == Status.CANCELED),
            "downloading_bytes_per_sec": round(sum(j.speed for j in jobs if j.status == Status.ACTIVE), 2),
        }


def urlparse_scheme(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).scheme



