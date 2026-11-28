"""DownloadManager: queue, concurrency, pause/resume/cancel, scheduling, hooks, categorization."""
from __future__ import annotations

import os
import shutil
import socket
import threading
import time
import uuid
from typing import Optional
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .categorize import categorize, category_dir
from ..engine.http import DownloadError, HttpEngine, file_checksum, validate_checksum_type
from .hooks import run_hook
from .model import Event, Job, Queue, Schedule, Status
from .probe import detect_protocol, probe, sanitize_filename
from .ratelimit import RateLimiter
from .scheduler import Scheduler
from .store import Store

CORE_PROTOCOLS = {"http", "https", "file"}


def aria2c_available() -> bool:
    return shutil.which("aria2c") is not None


def ytdlp_available() -> bool:
    return shutil.which("yt-dlp") is not None or shutil.which("youtube-dl") is not None


def default_state_dir() -> str:
    """Return central OpenDL state dir (project folder when editable, else ~/.opendl)."""
    env = os.environ.get("OPENDL_HOME") or os.environ.get("OPENDL_STATE_DIR")
    if env and env.strip():
        d = os.path.abspath(os.path.expanduser(env.strip()))
        os.makedirs(d, exist_ok=True)
        return d
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.dirname(os.path.dirname(here)), os.path.dirname(here)):
        if os.path.isfile(os.path.join(cand, "pyproject.toml")) and os.access(cand, os.W_OK):
            return cand
    fallback = os.path.join(os.path.expanduser("~"), ".opendl")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def default_db_path(filename: str = "opendl.db") -> str:
    """Return path inside the central OpenDL state directory."""
    return os.path.join(default_state_dir(), filename)


def default_download_dir() -> str:
    """Return user's Downloads folder if present, else <state_dir>/Downloads."""
    dl = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(dl):
        return os.path.abspath(dl)
    return os.path.join(default_state_dir(), "Downloads")


def _path_size(path: str) -> int:
    """Size of a file, or total size of all files under a directory."""
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
        if os.path.isdir(path):
            total = 0
            for root, _dirs, files in os.walk(path):
                for name in files:
                    try:
                        total += os.path.getsize(os.path.join(root, name))
                    except OSError:
                        pass
            return total
    except OSError:
        pass
    return 0


class _JobLimiter:
    """Apply both a per-job rate limit and the shared global rate limit."""

    def __init__(self, job_limiter: RateLimiter, global_limiter: RateLimiter):
        self._job = job_limiter
        self._global = global_limiter

    @property
    def rate(self) -> int:
        rates = [r for r in (self._job.rate, self._global.rate) if r > 0]
        return min(rates) if rates else 0

    def set_rate(self, rate: int) -> None:
        self._job.set_rate(rate)

    def acquire(self, n: int, *, stop_event=None, pause_event=None) -> bool:
        if not self._job.acquire(n, stop_event=stop_event, pause_event=pause_event):
            return False
        if not self._global.acquire(n, stop_event=stop_event, pause_event=pause_event):
            return False
        return True


class DownloadManager:
    def __init__(
        self,
        download_dir: Optional[str] = None,
        db_path: Optional[str] = None,
        max_concurrent: Optional[int] = None,
        default_connections: Optional[int] = None,
        backend: Optional[str] = None,
        speed_limit: Optional[int] = None,
        auto_categorize: Optional[bool] = None,
        on_event=None,
        redirect_guard=None,
    ):
        explicit_dl = os.path.abspath(os.path.expanduser(download_dir)) if (download_dir is not None and str(download_dir).strip()) else None
        if db_path:
            self.db_path = os.path.abspath(os.path.expanduser(db_path))
        elif explicit_dl:
            self.db_path = os.path.join(explicit_dl, "opendl.db")
        else:
            self.db_path = default_db_path()
        self.store = Store(self.db_path)

        saved_dir = self.store.get_setting("download_dir", None)
        if explicit_dl:
            self.download_dir = explicit_dl
        elif saved_dir and str(saved_dir).strip():
            self.download_dir = os.path.abspath(os.path.expanduser(str(saved_dir).strip()))
        else:
            self.download_dir = default_download_dir()
        os.makedirs(self.download_dir, exist_ok=True)

        default = self.store.get_queue("default")
        if max_concurrent is None:
            self.max_concurrent = max(1, default.concurrency) if default else 4
        else:
            self.max_concurrent = max(1, int(max_concurrent))
        if default is None:
            self.store.upsert_queue(Queue(name="default", concurrency=self.max_concurrent))
        elif max_concurrent is not None and default.concurrency != self.max_concurrent:
            default.concurrency = self.max_concurrent
            self.store.upsert_queue(default)

        saved_conn = self.store.get_setting("default_connections", 4)
        saved_backend = self.store.get_setting("backend", "auto")
        saved_limit = self.store.get_setting("speed_limit", 0)
        saved_cat = self.store.get_setting("auto_categorize", True)

        self.default_connections = max(1, int(default_connections if default_connections is not None else saved_conn))
        self.backend = str(backend if backend is not None else saved_backend)
        self.speed_limit = max(0, int(speed_limit if speed_limit is not None else saved_limit))
        self.auto_categorize = bool(auto_categorize if auto_categorize is not None else saved_cat)
        self.tui_theme = str(self.store.get_setting("tui_theme", os.environ.get("OPENDL_THEME", "magenta")))
        self.on_event = on_event
        self.redirect_guard = redirect_guard

        self._lock = threading.RLock()
        self._active: set = set()
        self._pause_flags: dict = {}
        self._stop_flags: dict = {}
        self._explicit_cancels: set = set()
        self._limiters: dict = {}
        self._global_limiter = RateLimiter(self.speed_limit)
        self._removed: set = set()
        self._global_stop = threading.Event()
        self._dispatcher: Optional[threading.Thread] = None
        self._scheduler: Optional[Scheduler] = None
        self._started = False
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

        self.domain_limiter = None
        self.auth = None
        self._load_domain_rules()

    def _load_domain_rules(self) -> None:
        dom_limits = self.store.get_setting("domain_limits", {})
        if isinstance(dom_limits, dict) and dom_limits:
            from ..extras import DomainRateLimiter
            lim = DomainRateLimiter()
            for dom, rate in dom_limits.items():
                if dom:
                    lim.set(str(dom), max(0, int(rate)))
            self.domain_limiter = lim
        dom_auth = self.store.get_setting("domain_auth", {})
        if isinstance(dom_auth, dict) and dom_auth:
            from ..extras.integrations import DomainAuth
            auth = DomainAuth()
            for dom, cfg in dom_auth.items():
                if not isinstance(cfg, dict):
                    continue
                if cfg.get("username") is not None:
                    auth.add_basic(dom, str(cfg["username"]), str(cfg.get("password", "")))
                if cfg.get("cookie"):
                    auth.add_cookie(dom, str(cfg["cookie"]))
                if cfg.get("insecure_tls"):
                    auth.insecure_tls_domains.add(dom.lower())
            self.auth = auth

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
        self.store.upsert_queue(q)
        if q.name == "default":
            self.max_concurrent = max(1, q.concurrency)
        return q

    def list_queues(self) -> list:
        return self.store.list_queues()

    def _queue(self, name: str) -> Optional[Queue]:
        return self.store.get_queue(name)

    def _dest_taken(self, dest: str) -> bool:
        norm = os.path.normcase(os.path.abspath(dest))
        for p in (dest, dest + ".part", dest + ".opendl", dest + ".opendl-parts"):
            if os.path.exists(p):
                return True
        for j in self.store.list_jobs():
            if not j.dest:
                continue
            if os.path.normcase(os.path.abspath(j.dest)) == norm and j.status in (
                Status.QUEUED, Status.ACTIVE, Status.PAUSED
            ):
                return True
        return False

    def _unique_dest(self, out_dir: str, filename: str) -> str:
        candidate = os.path.join(out_dir, filename)
        if not self._dest_taken(candidate):
            return candidate
        stem, ext = os.path.splitext(filename)
        for i in range(1, 10000):
            candidate = os.path.join(out_dir, f"{stem} ({i}){ext}")
            if not self._dest_taken(candidate):
                return candidate
        return os.path.join(out_dir, f"{stem}-{uuid.uuid4().hex[:8]}{ext}")

    # ---------------- schedules ----------------
    def add_schedule(self, s: Schedule) -> Schedule:
        self.store.upsert_schedule(s)
        return s

    def list_schedules(self) -> list:
        return self.store.list_schedules()

    def remove_schedule(self, sid: str) -> None:
        self.store.remove_schedule(sid)

    def _on_schedule(self, sched: Schedule):
        if sched.url:
            try:
                self.add(sched.url, queue=sched.queue)
            except Exception as e:
                self._emit("schedule.error", queue=sched.queue, data={"id": sched.id, "error": str(e)})
                return
        else:
            target = sched.target
            for job in self.store.list_jobs(status=Status.PAUSED.value):
                if target in (job.id, job.queue):
                    self.resume(job.id)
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
        if checksum:
            validate_checksum_type(checksum_type)
        if protocol == "file" or os.path.exists(url):
            return self._add_local_file(
                url, filename=filename, dest_dir=dest_dir, queue=queue,
                priority=priority, category=category, checksum=checksum,
                checksum_type=checksum_type, meta=meta,
            )
        info_filename = filename
        size = 0
        if protocol in CORE_PROTOCOLS:
            try:
                info = probe(url, timeout=3, redirect_guard=self.redirect_guard, auth=self.auth)
                if info.blocked_redirect:
                    raise DownloadError(f"blocked redirect: {info.blocked_redirect}")
                if not info_filename:
                    info_filename = info.filename
                size = max(0, info.size)
            except DownloadError:
                raise
            except Exception:
                pass
        if not info_filename:
            path_name = os.path.basename(urlparse(url).path.rstrip("/"))
            info_filename = sanitize_filename(path_name or "download")
        info_filename = sanitize_filename(info_filename)

        q = self._queue(queue or "default")
        cat = category or (categorize(info_filename) if self.auto_categorize else None)
        base_dir = dest_dir or (q.default_dir if q and q.default_dir else None) or self.download_dir
        if self.auto_categorize and cat and not dest_dir:
            out_dir = category_dir(cat, base_dir)
        else:
            out_dir = base_dir
        os.makedirs(out_dir, exist_ok=True)
        with self._lock:
            dest = self._unique_dest(out_dir, info_filename)
            job = Job(
                url=url, filename=os.path.basename(dest), dest=dest, status=Status.QUEUED,
                priority=priority, queue=queue or "default", protocol=protocol,
                backend=backend or self.backend, total=size,
                connections=connections or self.default_connections,
                speed_limit=max(0, int(speed_limit)), retries=retries, checksum_type=checksum_type,
                checksum=checksum, category=cat, schedule_id=schedule_id,
                meta={**(meta or {}), **({"mirrors": mirrors} if mirrors else {})},
            )
            self.store.upsert_job(job)
        self._emit("job.queued", job)
        return job

    def _add_local_file(
        self,
        src: str,
        *,
        filename=None,
        dest_dir=None,
        queue="default",
        priority=0,
        category=None,
        checksum=None,
        checksum_type="sha256",
        meta=None,
    ):
        if src.lower().startswith("file://"):
            p = urlparse(src)
            raw = url2pathname(unquote(p.path))
            if p.netloc and p.netloc not in ("", "localhost"):
                src = "//" + p.netloc + raw
            else:
                src = raw
        src = os.path.abspath(src)
        if os.path.isdir(src):
            raise ValueError(f"local source is a directory, not a file: {src}")
        if not os.path.isfile(src):
            raise FileNotFoundError(f"local file not found: {src}")
        if checksum:
            got = file_checksum(src, checksum_type)
            if got.lower() != checksum.lower():
                raise DownloadError(f"checksum mismatch ({checksum_type}): got {got}, expected {checksum}")

        name = sanitize_filename(filename or os.path.basename(src))
        q = self._queue(queue or "default")
        cat = category or (categorize(name) if self.auto_categorize else None)
        base = dest_dir or (q.default_dir if q and q.default_dir else None) or self.download_dir
        out_dir = category_dir(cat, base) if (self.auto_categorize and cat and not dest_dir) else base
        os.makedirs(out_dir, exist_ok=True)
        with self._lock:
            dest = os.path.join(out_dir, name)
            same_file = os.path.abspath(src) == os.path.abspath(dest)
            if not same_file and self._dest_taken(dest):
                dest = self._unique_dest(out_dir, name)
            copied = False
            if os.path.abspath(src) != os.path.abspath(dest):
                shutil.copy2(src, dest)
                copied = True
            job_meta = dict(meta or {})
            if not copied:
                job_meta["local_in_place"] = True
            pp = job_meta.get("post_process")
            if pp:
                from ..extras import post_process
                new_path = post_process(dest, **pp)
                if new_path and os.path.exists(new_path):
                    dest = os.path.abspath(new_path)
            size = os.path.getsize(dest) if os.path.exists(dest) else 0
            job = Job(
                url="file://" + src, filename=os.path.basename(dest), dest=dest,
                status=Status.COMPLETED, priority=priority, queue=queue, protocol="file",
                backend="file", total=size, downloaded=size, checksum_type=checksum_type,
                checksum=checksum, category=cat, finished=time.time(), meta=job_meta,
            )
            self.store.upsert_job(job)
        self._emit("job.completed", job)
        webhook = job_meta.get("webhook")
        if webhook:
            try:
                from .extras import notify
                notify("completed", f"downloaded {job.filename}", webhook=webhook, job_id=job.id, dest=job.dest)
            except Exception:
                pass
        return job

    def add_batch(self, urls: list, **kw) -> list:
        return [self.add(u, **kw) for u in urls if u and u.strip() and not u.strip().startswith("#")]

    # ---------------- lifecycle ----------------
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._global_stop.clear()
            recovered = self.store.recover_unfinished(self.worker_id, stale_after=300.0)
            if recovered:
                self._emit("recovered", data={"count": recovered})
            self._dispatcher = threading.Thread(target=self._loop, daemon=True)
            self._dispatcher.start()
            self._scheduler = Scheduler(
                get_schedules=lambda: self.store.list_schedules(enabled_only=True),
                on_fire=self._on_schedule, tick=5.0,
                get_last_fired=self.store.get_schedule_last_fired,
                set_last_fired=self.store.set_schedule_last_fired,
            )
            self._scheduler.start()

    def stop(self) -> None:
        with self._lock:
            self._started = False
            self._global_stop.set()
            ids = list(self._active)
            for jid in ids:
                p = self._pause_flags.get(jid)
                if p:
                    p.clear()
                ev = self._stop_flags.get(jid)
                if ev:
                    ev.set()
        if self._scheduler:
            self._scheduler.stop()
        if self._dispatcher:
            self._dispatcher.join(timeout=5)
        end = time.time() + 10
        while time.time() < end:
            with self._lock:
                if not self._active:
                    break
            time.sleep(0.1)

    def _sync_active_jobs(self) -> None:
        """Keep DB heartbeats alive and mirror cross-process pause/cancel flags."""
        with self._lock:
            ids = list(self._active)
        for jid in ids:
            try:
                self.store.touch_heartbeat(jid, self.worker_id)
                cur = self.store.get_job(jid)
                if cur is None:
                    with self._lock:
                        self._removed.add(jid)
                        ev = self._stop_flags.get(jid)
                        if ev:
                            ev.set()
                    continue
                if cur.status == Status.CANCELED:
                    with self._lock:
                        self._explicit_cancels.add(jid)
                        p = self._pause_flags.get(jid)
                        if p:
                            p.clear()
                        ev = self._stop_flags.get(jid)
                        if ev:
                            ev.set()
                elif cur.status == Status.PAUSED:
                    p = self._pause_flags.get(jid)
                    if p and not p.is_set():
                        p.set()
                elif cur.status == Status.ACTIVE:
                    p = self._pause_flags.get(jid)
                    if p and p.is_set():
                        p.clear()
            except Exception:
                pass

    def _loop(self) -> None:
        last_recover = time.time()
        last_heartbeat = time.time()
        while not self._global_stop.is_set():
            try:
                self._dispatch()
                now = time.time()
                if now - last_heartbeat >= 15:
                    self._sync_active_jobs()
                    last_heartbeat = now
                if now - last_recover > 60:
                    n = self.store.recover_unfinished(self.worker_id, stale_after=300.0)
                    if n:
                        self._emit("recovered", data={"count": n})
                    last_recover = now
            except Exception:
                pass
            self._global_stop.wait(0.2)

    def _queue_concurrency(self, name: str) -> int:
        q = self.store.get_queue(name)
        return max(1, q.concurrency) if q else self.max_concurrent

    def _running_unpaused_count(self) -> int:
        cnt = 0
        for jid in self._active:
            p = self._pause_flags.get(jid)
            if p is not None and p.is_set():
                continue
            cnt += 1
        return cnt

    def _dispatch(self) -> None:
        with self._lock:
            limit = self.max_concurrent
            queued = [j for j in self.store.list_jobs(status=Status.QUEUED.value)
                      if j.id not in self._active]
        for job in queued:
            with self._lock:
                if self._global_stop.is_set():
                    break
                if self._running_unpaused_count() >= limit:
                    break
                if job.id in self._active:
                    continue
                in_q = 0
                for jid in self._active:
                    p = self._pause_flags.get(jid)
                    if p is not None and p.is_set():
                        continue
                    aj = self.store.get_job(jid)
                    if aj is not None and aj.queue == job.queue:
                        in_q += 1
                if in_q >= self._queue_concurrency(job.queue):
                    continue
                if not self.store.claim_job(job.id, self.worker_id):
                    continue
                # Create control flags before starting the worker thread (eliminates cancel race).
                self._pause_flags[job.id] = threading.Event()
                self._stop_flags[job.id] = threading.Event()
                self._active.add(job.id)
            t = threading.Thread(target=self._run_job, args=(job.id,), kwargs={"already_claimed": True}, daemon=True)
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
            from ..engine.aria2 import Aria2Engine
            return Aria2Engine()
        if backend in ("ytdlp", "yt-dlp"):
            from ..engine.ytdlp import YtDlpEngine
            return YtDlpEngine()
        if backend in ("qbittorrent", "qb"):
            from ..engine.qbittorrent import QBittorrentEngine
            return QBittorrentEngine()
        return HttpEngine()

    def _run_job(self, job_id: str, *, already_claimed: bool = False) -> None:
        with self._lock:
            pause = self._pause_flags.setdefault(job_id, threading.Event())
            stop = self._stop_flags.setdefault(job_id, threading.Event())
        try:
            if not already_claimed and not self.store.claim_job(job_id, self.worker_id):
                return
            job = self.store.get_job(job_id)
            if not job:
                return
            if job.status == Status.PAUSED:
                return
            if job.status != Status.ACTIVE or stop.is_set():
                return
            job.status = Status.ACTIVE
            job.started = time.time()
            job.error = None
            job.worker = self.worker_id
            job.heartbeat = time.time()
            self.store.upsert_job(job)
            self._emit("job.started", job)

            engine = self._pick_engine(job)
            queue = self._queue(job.queue)
            job_rate = job.speed_limit or (queue.speed_limit if queue else 0)
            job_limiter = RateLimiter(job_rate)
            limiter = _JobLimiter(job_limiter, self._global_limiter)
            with self._lock:
                self._limiters[job_id] = limiter

            t0 = time.time()
            last = {"t": t0, "n": job.downloaded}

            def progress(downloaded, total):
                now = time.time()
                job.downloaded = downloaded
                if total:
                    job.total = total
                dt = now - last["t"]
                if dt >= 0.5:
                    job.speed = max(0.0, (downloaded - last["n"]) / dt) if dt > 0 else 0.0
                    last["t"] = now
                    last["n"] = downloaded
                    try:
                        alive = self.store.update_progress(
                            job_id, job.downloaded, job.total, job.speed, self.worker_id
                        )
                        if not alive:
                            cur = self.store.get_job(job_id)
                            if cur is None:
                                stop.set()
                            elif cur.status == Status.CANCELED:
                                with self._lock:
                                    self._explicit_cancels.add(job_id)
                                stop.set()
                            elif cur.status == Status.PAUSED:
                                pause.set()
                    except Exception:
                        pass

            mirrors = job.meta.get("mirrors", []) if isinstance(job.meta, dict) else []
            kw = dict(
                connections=job.connections,
                speed_limit=limiter.rate,
                retries=job.retries,
                progress=progress,
                stop_event=stop,
                pause_event=pause,
                checksum_type=job.checksum_type,
                checksum=job.checksum,
                redirect_guard=self.redirect_guard,
                limiter=limiter,
                domain_limiter=self.domain_limiter,
                auth=self.auth,
            )
            if engine.name == "aria2" and isinstance(job.meta, dict) and job.meta.get("aria2_args"):
                kw["aria2_args"] = job.meta["aria2_args"]
            if mirrors and engine.name == "http":
                from ..extras import download_with_mirrors
                out_path = download_with_mirrors(engine, [job.url, *mirrors], job.dest, **kw)
            else:
                out_path = engine.download(job.url, job.dest, **kw)

            if job_id in self._removed:
                return
            cur = self.store.get_job(job_id)
            if cur is None:
                return
            if stop.is_set() or cur.status == Status.CANCELED:
                if cur.status == Status.CANCELED:
                    with self._lock:
                        self._explicit_cancels.add(job_id)
                raise DownloadError("canceled")
            if cur.status == Status.PAUSED:
                return

            job = cur
            actual = os.path.abspath(out_path or job.dest)
            if not actual or not os.path.exists(actual):
                raise DownloadError(f"engine reported success but output is missing: {actual}")
            job.dest = actual
            job.filename = os.path.basename(actual)
            if job.checksum and os.path.isfile(actual):
                got = file_checksum(actual, job.checksum_type)
                if got.lower() != job.checksum.lower():
                    try:
                        os.remove(actual)
                    except OSError:
                        pass
                    raise DownloadError(f"checksum mismatch ({job.checksum_type}): got {got}, expected {job.checksum}")

            job.downloaded = _path_size(actual)
            if not job.total:
                job.total = job.downloaded

            pp = job.meta.get("post_process") if isinstance(job.meta, dict) else None
            if pp:
                try:
                    from ..extras import post_process
                    new_path = post_process(actual, **pp)
                    if new_path and os.path.exists(new_path):
                        actual = os.path.abspath(new_path)
                        job.dest = actual
                        job.filename = os.path.basename(actual)
                        job.downloaded = _path_size(actual)
                        if not job.total:
                            job.total = job.downloaded
                except Exception as e:
                    # Keep the downloaded file on disk, but accurately report failure.
                    raise DownloadError(f"post-process failed: {e}") from e

            job.status = Status.COMPLETED
            job.finished = time.time()
            job.speed = 0.0
            job.error = None
            job.worker = None
            job.heartbeat = 0.0
            self.store.upsert_job(job)
            self._emit("job.completed", job)
            self._run_queue_events(job.queue, "on_success", job)
            webhook = job.meta.get("webhook") if isinstance(job.meta, dict) else None
            if webhook:
                try:
                    from ..extras import notify
                    notify("completed", f"downloaded {job.filename}", webhook=webhook, job_id=job.id, dest=job.dest)
                except Exception:
                    pass
        except Exception as e:  # noqa
            if job_id in self._removed:
                return
            job = self.store.get_job(job_id)
            if job:
                if job.status == Status.PAUSED or pause.is_set():
                    job.status = Status.PAUSED
                    job.error = None
                    job.speed = 0.0
                    job.worker = None
                    job.heartbeat = 0.0
                    self.store.upsert_job(job)
                    self._emit("job.paused", job)
                elif stop.is_set() and job_id not in self._explicit_cancels and self._global_stop.is_set():
                    # Graceful daemon/TUI shutdown: return job to QUEUED for restart-resume.
                    job.status = Status.QUEUED
                    job.error = None
                    job.speed = 0.0
                    job.worker = None
                    job.heartbeat = 0.0
                    self.store.upsert_job(job)
                elif stop.is_set():
                    job.status = Status.CANCELED
                    job.error = "canceled"
                    job.finished = time.time()
                    job.speed = 0.0
                    job.worker = None
                    job.heartbeat = 0.0
                    self.store.upsert_job(job)
                    self._emit("job.canceled", job)
                    self._run_queue_events(job.queue, "on_stop", job)
                else:
                    job.status = Status.FAILED
                    job.error = str(e)
                    job.finished = time.time()
                    job.speed = 0.0
                    job.worker = None
                    job.heartbeat = 0.0
                    self.store.upsert_job(job)
                    self._emit("job.failed", job, data={"error": str(e)})
                    self._run_queue_events(job.queue, "on_stop", job)
        finally:
            with self._lock:
                self._active.discard(job_id)
                self._pause_flags.pop(job_id, None)
                self._stop_flags.pop(job_id, None)
                self._explicit_cancels.discard(job_id)
                self._limiters.pop(job_id, None)
                self._removed.discard(job_id)
            self._maybe_queue_empty(job_id)

    def _run_queue_events(self, queue_name: str, kind: str, job: Job):
        q = self.store.get_queue(queue_name)
        if q:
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
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status == Status.PAUSED:
                return True
            if job.status not in (Status.QUEUED, Status.ACTIVE):
                return False
            ev = self._pause_flags.get(job_id)
            if ev:
                ev.set()
            if self.store.set_job_status(job_id, Status.PAUSED, speed=0.0, only_if=(Status.QUEUED, Status.ACTIVE)):
                job.status = Status.PAUSED
                job.speed = 0.0
                self._emit("job.paused", job)
                return True
            cur = self.store.get_job(job_id)
            return cur is not None and cur.status == Status.PAUSED

    def resume(self, job_id: str) -> bool:
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status not in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                return False
            ev = self._pause_flags.get(job_id)
            if ev:
                ev.clear()
            if job_id in self._active and job.status == Status.PAUSED:
                if self.store.set_job_status(job_id, Status.ACTIVE, clear_error=True, only_if=(Status.PAUSED,)):
                    updated = self.store.get_job(job_id) or job
                    self._emit("job.resumed", updated)
                return True
            if self.store.set_job_status(
                job_id, Status.QUEUED, clear_error=True, clear_finished=True,
                speed=0.0, clear_worker=True,
                only_if=(Status.PAUSED, Status.FAILED, Status.CANCELED),
            ):
                updated = self.store.get_job(job_id) or job
                self._emit("job.resumed", updated)
                return True
            return False

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status in (Status.COMPLETED, Status.CANCELED):
                return True
            self._explicit_cancels.add(job_id)
            ev = self._stop_flags.get(job_id)
            if ev:
                ev.set()
            pause = self._pause_flags.get(job_id)
            if pause:
                pause.clear()
            if job_id not in self._active:
                now = time.time()
                if self.store.set_job_status(
                    job_id, Status.CANCELED, error="canceled", finished=now, speed=0.0,
                    clear_worker=True, only_if=(Status.QUEUED, Status.PAUSED, Status.FAILED, Status.ACTIVE),
                ):
                    job.status = Status.CANCELED
                    job.finished = now
                    self._emit("job.canceled", job)
            else:
                # Immediately reflect cancellation in DB so a slow/blocked thread can't finish unobserved.
                self.store.set_job_status(job_id, Status.CANCELED, error="canceled", speed=0.0,
                                          only_if=(Status.ACTIVE, Status.PAUSED, Status.QUEUED))
            return True

    def remove(self, job_id: str, purge: bool = False) -> bool:
        """Remove a job record."""
        job = self.store.get_job(job_id)
        if not job:
            return False
        with self._lock:
            if job_id in self._active:
                self._removed.add(job_id)
        self.cancel(job_id)
        in_place = isinstance(job.meta, dict) and bool(job.meta.get("local_in_place"))
        if purge and not in_place and job.dest and os.path.exists(job.dest):
            try:
                if os.path.isdir(job.dest):
                    shutil.rmtree(job.dest, ignore_errors=True)
                else:
                    os.remove(job.dest)
            except OSError:
                pass
        for suffix in (".part", ".opendl", ".opendl-parts"):
            p = (job.dest or "") + suffix
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.store.remove_job(job_id)
        return True

    def set_limit(self, job_id: str, bytes_per_sec: int) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        job.speed_limit = max(0, int(bytes_per_sec))
        self.store.upsert_job(job)
        lim = self._limiters.get(job_id)
        if lim is not None:
            lim.set_rate(job.speed_limit)
        return True

    def refresh(self, job_id: str, new_url: Optional[str] = None) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        if new_url:
            job.url = new_url
        if job.status in (Status.FAILED, Status.PAUSED, Status.CANCELED):
            job.status = Status.QUEUED
            job.error = None
            job.finished = None
            job.speed = 0.0
            job.worker = None
            job.heartbeat = 0.0
            self.store.upsert_job(job)
            self._emit("job.refreshed", job)
            return True
        self.store.upsert_job(job)
        return True

    def wait(self, job_ids: Optional[list] = None, timeout: Optional[float] = None) -> bool:
        """Block until given jobs (or all) finish. PAUSED is treated as terminal."""
        end = None if timeout is None else time.time() + timeout
        ids = set(job_ids) if job_ids else None
        while True:
            jobs = self.store.list_jobs()
            if ids is not None:
                jobs = [j for j in jobs if j.id in ids]
            pending = [j for j in jobs if j.status in (Status.QUEUED, Status.ACTIVE)]
            if not pending:
                final = [j for j in jobs if ids is None or j.id in ids]
                return all(j.status == Status.COMPLETED for j in final)
            if end is not None and time.time() > end:
                return False
            time.sleep(0.1)

    # ---------------- standalone fetch (no daemon) ----------------
    def fetch(self, url: str, dest_dir: Optional[str] = None, **kw) -> str:
        job = self.add(url, dest_dir=dest_dir, **kw)
        if job.status == Status.COMPLETED and job.dest and os.path.exists(job.dest):
            return job.dest
        claimed = self.store.claim_job(job.id, self.worker_id)
        if claimed:
            with self._lock:
                self._pause_flags[job.id] = threading.Event()
                self._stop_flags[job.id] = threading.Event()
                self._active.add(job.id)
            try:
                self._run_job(job.id, already_claimed=True)
            finally:
                with self._lock:
                    self._active.discard(job.id)
        else:
            self.wait([job.id], timeout=None)
        job = self.store.get_job(job.id)
        if job and job.status == Status.COMPLETED and job.dest and os.path.exists(job.dest):
            return job.dest
        raise DownloadError((job.error if job else "fetch failed") or "fetch failed")

    def set_max_concurrent(self, n: int) -> int:
        n = max(1, int(n))
        self.max_concurrent = n
        q = self._queue("default")
        if q is not None:
            q.concurrency = n
            self.store.upsert_queue(q)
        return n

    def set_concurrency(self, n: int) -> int:
        return self.set_max_concurrent(n)

    def set_global_speed_limit(self, bytes_per_sec: int, *, persist: bool = True) -> int:
        val = max(0, int(bytes_per_sec))
        self.speed_limit = val
        self._global_limiter.set_rate(val)
        if persist:
            self.store.set_setting("speed_limit", val)
        return val

    def get_config(self) -> dict:
        dom_limits = self.store.get_setting("domain_limits", {})
        if not isinstance(dom_limits, dict):
            dom_limits = {}
        if self.domain_limiter is not None and hasattr(self.domain_limiter, "rates"):
            dom_limits = {**dom_limits, **self.domain_limiter.rates}
        dom_limits = {k: v for k, v in dom_limits.items() if isinstance(v, (int, float)) and v > 0}
        raw_auth = self.store.get_setting("domain_auth", {})
        safe_auth = {}
        if isinstance(raw_auth, dict):
            for dom, cfg in raw_auth.items():
                if isinstance(cfg, dict):
                    safe_auth[dom] = {
                        "username": cfg.get("username"),
                        "has_password": bool(cfg.get("password")),
                        "has_cookie": bool(cfg.get("cookie")),
                        "insecure_tls": bool(cfg.get("insecure_tls")),
                    }
        return {
            "download_dir": self.download_dir,
            "db": self.db_path,
            "max_concurrent": self.max_concurrent,
            "default_connections": self.default_connections,
            "backend": self.backend,
            "speed_limit": self.speed_limit,
            "auto_categorize": self.auto_categorize,
            "tui_theme": getattr(self, "tui_theme", "magenta"),
            "domain_limits": dom_limits,
            "domain_auth": safe_auth,
            "aria2c_available": aria2c_available(),
            "ytdlp_available": ytdlp_available(),
        }

    def update_config(
        self,
        *,
        max_concurrent: Optional[int] = None,
        speed_limit: Optional[int] = None,
        default_connections: Optional[int] = None,
        backend: Optional[str] = None,
        auto_categorize: Optional[bool] = None,
        download_dir: Optional[str] = None,
        tui_theme: Optional[str] = None,
    ) -> dict:
        if max_concurrent is not None:
            self.set_max_concurrent(int(max_concurrent))
        if speed_limit is not None:
            self.set_global_speed_limit(int(speed_limit), persist=True)
        if default_connections is not None:
            self.default_connections = max(1, int(default_connections))
            self.store.set_setting("default_connections", self.default_connections)
        if backend is not None:
            self.backend = str(backend)
            self.store.set_setting("backend", self.backend)
        if auto_categorize is not None:
            self.auto_categorize = bool(auto_categorize)
            self.store.set_setting("auto_categorize", self.auto_categorize)
        if download_dir is not None and str(download_dir).strip():
            d = os.path.abspath(os.path.expanduser(str(download_dir).strip()))
            os.makedirs(d, exist_ok=True)
            self.download_dir = d
            self.store.set_setting("download_dir", d)
        if tui_theme is not None and str(tui_theme).strip():
            self.tui_theme = str(tui_theme).strip().lower()
            self.store.set_setting("tui_theme", self.tui_theme)
        return self.get_config()

    def update_job(
        self,
        job_id: str,
        *,
        url: Optional[str] = None,
        priority: Optional[int] = None,
        queue: Optional[str] = None,
        connections: Optional[int] = None,
        speed_limit: Optional[int] = None,
        backend: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        job = self.store.get_job(job_id)
        if not job:
            return False
        fields: dict = {}
        if url is not None and url.strip() and url.strip() != job.url:
            fields["url"] = url.strip()
        if priority is not None:
            fields["priority"] = int(priority)
        if queue is not None and queue.strip():
            fields["queue"] = queue.strip()
        if connections is not None:
            fields["connections"] = max(1, int(connections))
        if speed_limit is not None:
            fields["speed_limit"] = max(0, int(speed_limit))
            lim = self._limiters.get(job_id)
            if lim is not None:
                lim.set_rate(fields["speed_limit"])
        if backend is not None and backend.strip():
            fields["backend"] = backend.strip()
        if category is not None:
            fields["category"] = category.strip() or None
        if fields:
            self.store.update_job_fields(job_id, **fields)
        return True

    def remove_queue(self, name: str) -> bool:
        return self.store.remove_queue(name)

    def toggle_schedule(self, sid: str, enabled: Optional[bool] = None) -> Optional[bool]:
        cur = next((s for s in self.store.list_schedules() if s.id == sid), None)
        if cur is None:
            return None
        nxt = (not cur.enabled) if enabled is None else bool(enabled)
        self.store.set_schedule_enabled(sid, nxt)
        return nxt

    def verify_job_checksum(self, job_id: str, checksum_type: Optional[str] = None) -> dict:
        job = self.store.get_job(job_id)
        if not job or not job.dest or not os.path.isfile(job.dest):
            return {"ok": False, "error": "file missing"}
        kind = checksum_type or job.checksum_type or "sha256"
        got = file_checksum(job.dest, kind)
        matched = (got.lower() == job.checksum.lower()) if (job.checksum and kind.lower() == (job.checksum_type or "sha256").lower()) else None
        return {"ok": True, "checksum_type": kind, "checksum": got, "expected": job.checksum, "matched": matched}

    def set_domain_limit(self, domain: str, rate: int) -> dict:
        d = domain.strip().lower()
        if not d:
            return self.get_config()["domain_limits"]
        r = max(0, int(rate))
        saved = self.store.get_setting("domain_limits", {})
        if not isinstance(saved, dict):
            saved = {}
        if r == 0:
            saved.pop(d, None)
        else:
            saved[d] = r
        self.store.set_setting("domain_limits", saved)
        if self.domain_limiter is None:
            from ..extras import DomainRateLimiter
            self.domain_limiter = DomainRateLimiter()
        self.domain_limiter.set(d, r)
        if r == 0:
            self.domain_limiter.rates.pop(d, None)
        return saved

    def set_domain_auth(
        self,
        domain: str,
        *,
        username: Optional[str] = None,
        password: Optional[str] = None,
        cookie: Optional[str] = None,
        insecure_tls: Optional[bool] = None,
        remove: bool = False,
    ) -> dict:
        d = domain.strip().lower()
        saved = self.store.get_setting("domain_auth", {})
        if not isinstance(saved, dict):
            saved = {}
        if remove:
            saved.pop(d, None)
        elif d:
            entry = dict(saved.get(d) or {})
            if username is not None:
                entry["username"] = username
            if password is not None:
                entry["password"] = password
            if cookie is not None:
                entry["cookie"] = cookie
            if insecure_tls is not None:
                entry["insecure_tls"] = bool(insecure_tls)
            saved[d] = entry
        self.store.set_setting("domain_auth", saved)
        self.auth = None
        self._load_domain_rules()
        return self.get_config()["domain_auth"]

    def pause_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.ACTIVE, Status.QUEUED) and self.pause(j.id))

    def resume_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED) and self.resume(j.id))

    def cancel_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED) and self.cancel(j.id))

    def purge_completed(self, remove_files: bool = False) -> int:
        n = 0
        for j in self.list():
            if j.status in (Status.COMPLETED, Status.CANCELED, Status.FAILED):
                if self.remove(j.id, purge=remove_files):
                    n += 1
        return n

    def stats(self) -> dict:
        jobs = self.store.list_jobs()
        return {
            "total": len(jobs),
            "active": sum(1 for j in jobs if j.status == Status.ACTIVE),
            "queued": sum(1 for j in jobs if j.status == Status.QUEUED),
            "paused": sum(1 for j in jobs if j.status == Status.PAUSED),
            "completed": sum(1 for j in jobs if j.status == Status.COMPLETED),
            "failed": sum(1 for j in jobs if j.status == Status.FAILED),
            "canceled": sum(1 for j in jobs if j.status == Status.CANCELED),
            "downloading_bytes_per_sec": round(sum(j.speed for j in jobs if j.status == Status.ACTIVE), 2),
            "max_concurrent": self.max_concurrent,
        }
