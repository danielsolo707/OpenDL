"""DownloadManager: queue, concurrency, pause/resume/cancel, scheduling, hooks, categorization."""
from __future__ import annotations

import inspect
import logging
import os
import shutil
import socket
import sys
import threading
import time
import uuid
from typing import Any, List, Optional

try:  # POSIX advisory locking
    import fcntl  # type: ignore
except Exception:  # pragma: no cover - non-POSIX
    fcntl = None  # type: ignore
try:  # Windows advisory locking
    import msvcrt  # type: ignore
except Exception:  # pragma: no cover - non-Windows
    msvcrt = None  # type: ignore
from urllib.parse import unquote, urlparse

from .categorize import categorize, category_dir
from .errors import ChecksumMismatchError, DownloadError, DownloadPaused, file_checksum, validate_checksum_type
from .fsutil import (
    check_disk_space_and_writable,
    find_orphaned_temp_files,
    fit_path_for_os,
    quarantine_file,
    secure_dir_permissions,
)
from .hooks import run_hook
from .model import Event, Job, PRIORITY_HIGH, Queue, Schedule, Status, parse_priority
from .net import redact_url, url_has_credentials
from .policy import (
    check_policy_disk_budget,
    effective_origin_policy,
    policy_redirect_guard,
    validate_policy_backend,
    validate_policy_caps,
    validate_policy_path,
    validate_policy_url,
)
from .power import SleepInhibitor, VALID_PREVENT_SLEEP_MODES
from .probe import detect_protocol, probe, sanitize_filename
from .ratelimit import ConnectionGovernor, RateLimiter
from .scheduler import Scheduler
from .store import Store
from .transfer import telemetry_from_disk

CORE_PROTOCOLS = {"http", "https", "file"}
VALID_PROXY_MODES = {"system", "direct", "custom"}
VALID_DUPLICATE_POLICIES = {"smart", "resume", "skip", "rename", "overwrite", "error"}
VALID_TRAFFIC_MODES = ("high", "medium", "low", "snail")
DEFAULT_SNAIL_SPEED_LIMIT = 51200       # 50 KiB/s
DEFAULT_LOW_SPEED_LIMIT = 262144        # 256 KiB/s
DEFAULT_MEDIUM_SPEED_LIMIT = 2097152    # 2 MiB/s

_log = logging.getLogger("opendl.manager")


class _WorkerLock:
    """OS-level lock so only one manager dispatches jobs for a given DB.

    The lock is held for the lifetime of the manager and is released by the OS
    if the process dies, preventing two MCP/TUI/CLI managers from claiming
    different jobs from the same SQLite database at the same time.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._fh = None
        self._fallback = False

    def acquire(self) -> None:
        if fcntl is not None or msvcrt is not None:
            fh = open(self.path, "a+b")
            try:
                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:  # msvcrt.locking needs at least one byte
                    fh.write(b"\x00")
                    fh.flush()
                fh.seek(0)
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                fh.seek(0)
                fh.truncate()
                fh.write(str(os.getpid()).encode("ascii"))
                fh.flush()
                self._fh = fh
            except Exception:
                fh.close()
                raise
            return
        # Exotic platform fallback: exclusive-create sentinel file.
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, str(os.getpid()).encode("ascii"))
        finally:
            os.close(fd)
        self._fallback = True

    def release(self) -> None:
        if self._fallback:
            self._fallback = False
            try:
                os.unlink(self.path)
            except OSError:
                pass
            return
        fh = self._fh
        if fh is None:
            return
        self._fh = None
        try:
            fh.seek(0)
            if msvcrt is not None:
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            elif fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()
        # The lock file is intentionally kept: unlinking it after unlock lets a
        # waiting process lock the old inode while another locks a freshly
        # created file, giving two dispatchers for the same DB.


def aria2c_available() -> bool:
    return shutil.which("aria2c") is not None


def ytdlp_available() -> bool:
    return shutil.which("yt-dlp") is not None or shutil.which("youtube-dl") is not None


def default_state_dir() -> str:
    """Return standard per-user OpenDL state directory (never inside a source checkout).

    Precedence: OPENDL_STATE_DIR > OPENDL_HOME > OS standard per-user state dir:
    - Windows: %LOCALAPPDATA%\\OpenDL
    - macOS:   ~/Library/Application Support/OpenDL
    - POSIX:   ${XDG_STATE_HOME:-~/.local/state}/opendl
    """
    env = os.environ.get("OPENDL_STATE_DIR") or os.environ.get("OPENDL_HOME")
    if env and env.strip():
        d = os.path.abspath(os.path.expanduser(env.strip()))
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        d = os.path.abspath(os.path.join(base, "OpenDL"))
    elif sys.platform == "darwin":
        d = os.path.abspath(os.path.join(os.path.expanduser("~"), "Library", "Application Support", "OpenDL"))
    else:
        xdg = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
        d = os.path.abspath(os.path.join(os.path.expanduser(xdg), "opendl"))
    os.makedirs(d, mode=0o700, exist_ok=True)
    secure_dir_permissions(d)
    return d


def default_db_path(filename: str = "opendl.db") -> str:
    """Return path inside the central OpenDL state directory."""
    return os.path.join(default_state_dir(), filename)


def _windows_known_downloads_dir() -> Optional[str]:
    """Resolve the user's real Windows Downloads Known Folder via SHGetKnownFolderPath."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        # FOLDERID_Downloads = {374DE290-123F-4565-9164-39C4925E467B}
        # FOLDERID_Profile   = {5E6C858F-0E22-4760-9AFE-EA3317B67173}
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32

        def _query_known_folder(d1: int, d2: int, d3: int, d4: tuple[int, ...]) -> Optional[str]:
            guid = _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
            path_ptr = ctypes.c_wchar_p()
            hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path_ptr))
            try:
                if hr == 0 and path_ptr.value:
                    return str(path_ptr.value)
            finally:
                if path_ptr.value:
                    ole32.CoTaskMemFree(path_ptr)
            return None

        dl = _query_known_folder(0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
        profile = _query_known_folder(0x5E6C858F, 0x0E22, 0x4760, (0x9A, 0xFE, 0xEA, 0x33, 0x17, 0xB6, 0x71, 0x73))
        if dl:
            return dl if not profile else f"{profile}\x00{dl}"
    except Exception:
        return None
    return None


def _xdg_downloads_dir(home: str) -> Optional[str]:
    """Resolve XDG_DOWNLOAD_DIR on POSIX systems without spawning subprocesses."""
    env_val = os.environ.get("XDG_DOWNLOAD_DIR", "").strip()
    if env_val:
        return os.path.expanduser(env_val.replace("$HOME", home))
    cfg = os.path.join(home, ".config", "user-dirs.dirs")
    if not os.path.isfile(cfg):
        return None
    try:
        with open(cfg, encoding="utf-8", errors="ignore") as f:
            for raw in f:
                line = raw.strip()
                if line.startswith("XDG_DOWNLOAD_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    val = val.replace("$HOME", home)
                    if val:
                        return os.path.expanduser(val)
    except OSError:
        return None
    return None


def default_download_dir() -> str:
    """Return user's OS Downloads folder if present, else <state_dir>/Downloads."""
    env_dl = os.environ.get("OPENDL_DOWNLOAD_DIR", "").strip()
    if env_dl:
        return os.path.abspath(os.path.expanduser(env_dl))
    home = os.path.expanduser("~")
    candidates: list[str] = []
    if os.name == "nt":
        # Respect explicit USERPROFILE overrides in tests/sandboxes, while honoring redirected
        # Known Folders (e.g. D:\Downloads) for real interactive Windows accounts.
        win_info = _windows_known_downloads_dir()
        if win_info:
            if "\x00" in win_info:
                real_profile, win_dl = win_info.split("\x00", 1)
                if os.path.normcase(os.path.abspath(home)) == os.path.normcase(os.path.abspath(real_profile)):
                    candidates.append(win_dl)
            else:
                candidates.append(win_info)
    elif sys.platform != "darwin":
        xdg_dl = _xdg_downloads_dir(home)
        if xdg_dl:
            candidates.append(xdg_dl)
    candidates.append(os.path.join(home, "Downloads"))
    for cand in candidates:
        if cand and os.path.isdir(cand):
            return os.path.abspath(cand)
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
    """Apply per-job, shared per-queue, and shared global rate limits together."""

    def __init__(self, job_limiter: RateLimiter, global_limiter: RateLimiter, queue_limiter: Optional[RateLimiter] = None):
        self._job = job_limiter
        self._queue = queue_limiter
        self._global = global_limiter

    @property
    def rate(self) -> int:
        cands = [self._job.rate, self._global.rate]
        if self._queue is not None:
            cands.append(self._queue.rate)
        rates = [r for r in cands if r > 0]
        return min(rates) if rates else 0

    def set_rate(self, rate: int) -> None:
        self._job.set_rate(rate)

    def acquire(self, n: int, *, stop_event=None, pause_event=None) -> bool:
        if not self._job.acquire(n, stop_event=stop_event, pause_event=pause_event):
            return False
        if self._queue is not None and not self._queue.acquire(n, stop_event=stop_event, pause_event=pause_event):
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
        proxy_mode: Optional[str] = None,
        proxy_url: Optional[str] = None,
        duplicate_policy: Optional[str] = None,
        user_agent: Optional[str] = None,
    ):
        explicit_dl = os.path.abspath(os.path.expanduser(download_dir)) if (download_dir is not None and str(download_dir).strip()) else None
        # State (SQLite DB, master key, daemon token) always stays in the
        # per-user state directory unless --db explicitly says otherwise.
        # The download folder (-o / --download-dir) only controls where
        # downloaded files are written.
        if db_path:
            self.db_path = os.path.abspath(os.path.expanduser(db_path))
        else:
            self.db_path = default_db_path()
        self.store = Store(self.db_path)
        self._worker_lock = _WorkerLock(self.db_path + ".worker.lock")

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
        saved_cat = self.store.get_setting("auto_categorize", False)
        saved_pm = self.store.get_setting("proxy_mode", "system")
        saved_pu = self.store.get_setting("proxy_url", "")
        saved_dp = self.store.get_setting("duplicate_policy", "smart")
        saved_ua = self.store.get_setting("user_agent", "")
        saved_max_host = self.store.get_setting("max_connections_per_host", 8)
        saved_max_total = self.store.get_setting("max_total_connections", 32)
        saved_tmode = str(self.store.get_setting("traffic_mode", "high") or "high").strip().lower()
        saved_prev_tmode = str(self.store.get_setting("prev_traffic_mode", "high") or "high").strip().lower()
        saved_snail_lim = self.store.get_setting("snail_speed_limit", DEFAULT_SNAIL_SPEED_LIMIT)
        saved_psleep = str(self.store.get_setting("prevent_sleep", "off") or "off").strip().lower()

        self.default_connections = max(1, int(default_connections if default_connections is not None else saved_conn))
        self.max_connections_per_host = max(0, int(saved_max_host if saved_max_host is not None else 8))
        self.max_total_connections = max(0, int(saved_max_total if saved_max_total is not None else 32))
        self.traffic_mode = saved_tmode if saved_tmode in VALID_TRAFFIC_MODES else "high"
        self._prev_traffic_mode = saved_prev_tmode if saved_prev_tmode in VALID_TRAFFIC_MODES and saved_prev_tmode != "snail" else "high"
        self.snail_speed_limit = max(1024, int(saved_snail_lim if saved_snail_lim is not None else DEFAULT_SNAIL_SPEED_LIMIT))
        self.prevent_sleep = saved_psleep if saved_psleep in VALID_PREVENT_SLEEP_MODES else "off"
        self.backend = str(backend if backend is not None else saved_backend)
        self.speed_limit = max(0, int(speed_limit if speed_limit is not None else saved_limit))
        self.auto_categorize = bool(auto_categorize if auto_categorize is not None else saved_cat)
        pm = str(proxy_mode if proxy_mode is not None else saved_pm).strip().lower()
        self.proxy_mode = pm if pm in VALID_PROXY_MODES else "system"
        self.proxy_url = str(proxy_url if proxy_url is not None else (saved_pu or "")).strip()
        dp = str(duplicate_policy if duplicate_policy is not None else saved_dp).strip().lower()
        self.duplicate_policy = dp if dp in VALID_DUPLICATE_POLICIES else "smart"
        self.user_agent = str(user_agent if user_agent is not None else (saved_ua or "")).strip()
        self.tui_theme = str(self.store.get_setting("tui_theme", os.environ.get("OPENDL_THEME", "abyssal")))
        self.on_event = on_event
        self.redirect_guard = redirect_guard

        self._lock = threading.RLock()
        self._active: set = set()
        self._releases_on_pause: set = set()
        self._pause_flags: dict = {}
        self._stop_flags: dict = {}
        self._explicit_cancels: set = set()
        self._limiters: dict = {}
        self._live_speed_hooks: dict = {}
        self._live_telemetry: dict[str, dict] = {}
        self._reserved_dests: dict[str, str] = {}
        self._queue_limiters: dict[str, RateLimiter] = {}
        self._global_limiter = RateLimiter(self.speed_limit)
        self.connection_governor = ConnectionGovernor(
            max_per_host=self.max_connections_per_host,
            max_total=self.max_total_connections,
        )
        self._sleep_inhibitor = SleepInhibitor()
        self._non_resumable_jobs: set[str] = set()
        self._removed: set = set()
        self._global_stop = threading.Event()
        self._wake_event = threading.Event()
        self._dispatcher: Optional[threading.Thread] = None
        self._scheduler: Optional[Scheduler] = None
        self._standby_thread: Optional[threading.Thread] = None
        self._started = False
        self._passive = False
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._seen_settings_rev: int = int(self.store.get_setting("_settings_rev", 0) or 0)

        self.domain_limiter = None
        self.auth = None
        self._load_domain_rules()

    def _load_domain_rules(self) -> None:
        dom_limits = self.store.get_setting("domain_limits", {})
        new_lim = None
        if isinstance(dom_limits, dict) and dom_limits:
            from ..extras import DomainRateLimiter
            lim = DomainRateLimiter()
            for dom, rate in dom_limits.items():
                if dom:
                    lim.set(str(dom), max(0, int(rate)))
            new_lim = lim
        dom_auth = self.store.get_setting("domain_auth", {})
        new_auth = None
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
            new_auth = auth
        self.domain_limiter = new_lim
        self.auth = new_auth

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
                _log.debug("on_event callback failed for %s", type_, exc_info=True)

    # ---------------- queues ----------------
    def _queue_limiter(self, name: str) -> RateLimiter:
        qname = name or "default"
        q = self._queue(qname)
        qrate = max(0, int(q.speed_limit)) if q else 0
        with self._lock:
            lim = self._queue_limiters.get(qname)
            if lim is None:
                lim = RateLimiter(qrate)
                self._queue_limiters[qname] = lim
            elif lim.rate != qrate:
                lim.set_rate(qrate)
            return lim

    def add_queue(self, q: Queue) -> Queue:
        self.store.upsert_queue(q)
        if q.name == "default":
            self.max_concurrent = max(1, q.concurrency)
        with self._lock:
            qlim = self._queue_limiters.get(q.name)
            if qlim is not None:
                qlim.set_rate(max(0, int(q.speed_limit)))
        self._seen_settings_rev = self.store.bump_settings_rev()
        return q

    def list_queues(self) -> list:
        return self.store.list_queues()

    def _queue(self, name: str) -> Optional[Queue]:
        return self.store.get_queue(name)

    def _dest_taken(self, dest: str, *, active_dests: Optional[set[str]] = None) -> bool:
        norm = os.path.normcase(os.path.abspath(dest))
        for p in (dest, dest + ".part", dest + ".opendl", dest + ".opendl-parts"):
            if os.path.exists(p):
                return True
        if active_dests is not None:
            return norm in active_dests
        for j in self.store.list_jobs():
            if not j.dest:
                continue
            if os.path.normcase(os.path.abspath(j.dest)) == norm and j.status in (
                Status.QUEUED, Status.ACTIVE, Status.PAUSED
            ):
                return True
        return False

    def _active_dests_set(self, *, exclude_job_id: Optional[str] = None) -> set[str]:
        out = {
            os.path.normcase(os.path.abspath(j.dest))
            for j in self.store.list_jobs()
            if j.dest and j.id != exclude_job_id and j.status in (Status.QUEUED, Status.ACTIVE, Status.PAUSED)
        }
        for jid, nd in self._reserved_dests.items():
            if jid != exclude_job_id and nd:
                out.add(nd)
        return out

    def _unique_dest(
        self,
        out_dir: str,
        filename: str,
        *,
        active_dests: Optional[set[str]] = None,
        exclude_job_id: Optional[str] = None,
    ) -> str:
        safe_fn = fit_path_for_os(out_dir, filename)
        taken = self._active_dests_set(exclude_job_id=exclude_job_id) if active_dests is None else active_dests
        candidate = os.path.join(out_dir, safe_fn)
        if not self._dest_taken(candidate, active_dests=taken):
            return candidate
        stem, ext = os.path.splitext(safe_fn)
        for i in range(1, 10000):
            cand_fn = fit_path_for_os(out_dir, f"{stem} ({i}){ext}")
            candidate = os.path.join(out_dir, cand_fn)
            if not self._dest_taken(candidate, active_dests=taken):
                return candidate
        return os.path.join(out_dir, fit_path_for_os(out_dir, f"{stem}-{uuid.uuid4().hex[:8]}{ext}"))

    # ---------------- schedules ----------------
    def add_schedule(self, s: Schedule) -> Schedule:
        self.store.upsert_schedule(s)
        return s

    def list_schedules(self) -> list:
        return self.store.list_schedules()

    def remove_schedule(self, sid: str) -> None:
        self.store.remove_schedule(sid)

    def _on_schedule(self, sched: Schedule):
        policy = effective_origin_policy(sched)
        if sched.url:
            try:
                if policy is not None:
                    roots = policy.get("allowed_roots") or []
                    dest_dir = roots[0] if roots else None
                    allowed_b = policy.get("allowed_backends") or ["http"]
                    backend = allowed_b[0] if len(allowed_b) == 1 else "auto"
                    self.add(
                        sched.url,
                        dest_dir=dest_dir,
                        queue=sched.queue,
                        backend=backend,
                        meta={"origin": policy.get("origin", "mcp"), "actor": "schedule"},
                        origin_policy=policy,
                    )
                else:
                    self.add(sched.url, queue=sched.queue)
            except Exception as e:
                self._emit("schedule.error", queue=sched.queue, data={"id": sched.id, "error": str(e)})
                return
        else:
            target = sched.target
            for job in self.store.list_jobs(status=Status.PAUSED.value):
                if target in (job.id, job.queue):
                    if policy is not None:
                        jpol = effective_origin_policy(job)
                        if jpol is None or jpol.get("origin") != policy.get("origin"):
                            continue
                        if job.dest:
                            try:
                                validate_policy_path(policy, job.dest)
                            except DownloadError:
                                continue
                    self.resume(job.id)
        self._emit("schedule.fired", queue=sched.queue, data={"id": sched.id, "queue": sched.queue, "target": sched.target})

    # ---------------- add ----------------
    def _pick_duplicate_match(
        self,
        url: str,
        dest_dir: Optional[str],
        *,
        matches: Optional[list] = None,
    ) -> Optional[Job]:
        matches = self.store.find_jobs_by_url(url) if matches is None else list(matches)
        if not matches:
            return None
        if dest_dir:
            norm_dir = os.path.normcase(os.path.abspath(os.path.expanduser(dest_dir)))
            matches = [
                j for j in matches
                if j.dest and os.path.normcase(os.path.dirname(os.path.abspath(j.dest))) == norm_dir
            ]
            if not matches:
                return None

        def _score(j: Job):
            if j.status in (Status.ACTIVE, Status.QUEUED):
                return (0, 0, -j.downloaded, -(j.created or 0.0))
            if j.status == Status.COMPLETED and j.dest and os.path.exists(j.dest):
                return (1, 0, -j.downloaded, -(j.created or 0.0))
            if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                has_part = 1 if (j.dest and (os.path.exists(j.dest + ".part") or os.path.exists(j.dest + ".opendl"))) else 0
                return (2, -has_part, -j.downloaded, -(j.created or 0.0))
            return (3, 0, -j.downloaded, -(j.created or 0.0))

        return min(matches, key=_score)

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
        retries: Optional[int] = None,
        category: Optional[str] = None,
        schedule_id: Optional[str] = None,
        meta: Optional[dict] = None,
        mirrors: Optional[list] = None,
        on_duplicate: Optional[str] = None,
        origin_policy: Optional[dict] = None,
    ) -> Job:
        policy_obj = dict(origin_policy) if isinstance(origin_policy, dict) and origin_policy else None
        protocol = detect_protocol(url)
        if checksum:
            validate_checksum_type(checksum_type)
        if policy_obj is not None:
            url = validate_policy_url(policy_obj, url)
            protocol = detect_protocol(url)
            eff_conns = max(1, int(connections)) if connections is not None else min(
                self.default_connections, int(policy_obj.get("max_connections") or self.default_connections)
            )
            eff_retries = max(0, int(retries)) if retries is not None else min(
                3, int(policy_obj.get("max_retries") if policy_obj.get("max_retries") is not None else 3)
            )
            validate_policy_caps(policy_obj, connections=eff_conns, retries=eff_retries)
            connections = eff_conns
            retries = eff_retries
            backend = validate_policy_backend(policy_obj, backend or self.backend)
            if dest_dir:
                dest_dir = validate_policy_path(policy_obj, dest_dir)
            else:
                roots = policy_obj.get("allowed_roots") or []
                if not roots:
                    raise DownloadError("origin policy has no allowed_roots configured")
                dest_dir = os.path.abspath(roots[0])
            if mirrors:
                for murl in mirrors:
                    validate_policy_url(policy_obj, murl)
            if isinstance(meta, dict):
                clean_meta = dict(meta)
                if not policy_obj.get("allow_post_process"):
                    clean_meta.pop("post_process", None)
                if not policy_obj.get("allow_hooks"):
                    clean_meta.pop("webhook", None)
                if not policy_obj.get("allow_aria2_args"):
                    clean_meta.pop("aria2_args", None)
                meta = clean_meta
        else:
            retries = 3 if retries is None else max(0, int(retries))
        if self.redirect_guard is not None and protocol in CORE_PROTOCOLS:
            try:
                if not self.redirect_guard(url):
                    raise DownloadError(f"blocked url: {url}")
            except DownloadError:
                raise
            except Exception as exc:
                raise DownloadError(f"blocked url: {url}") from exc
        if protocol == "file":
            if policy_obj is not None:
                raise DownloadError("local file:// sources are blocked by origin policy")
            eff_file_dup = (on_duplicate or "").strip().lower()
            if eff_file_dup == "policy":
                eff_file_dup = self.duplicate_policy
            return self._add_local_file(
                url, filename=filename, dest_dir=dest_dir, queue=queue,
                priority=priority, category=category, checksum=checksum,
                checksum_type=checksum_type, meta=meta,
                on_duplicate=eff_file_dup or "rename",
            )

        if on_duplicate is None:
            policy = "rename"
        elif str(on_duplicate).strip().lower() == "policy":
            policy = self.duplicate_policy
        else:
            policy = str(on_duplicate).strip().lower()
        if policy not in VALID_DUPLICATE_POLICIES:
            policy = "smart"

        if policy != "rename":
            with self._lock:
                existing = self._pick_duplicate_match(url, dest_dir)
                if existing is not None and policy_obj is not None:
                    # Never let a policy-confined caller adopt an unconfined/out-of-root job.
                    ex_pol = effective_origin_policy(existing)
                    try:
                        if ex_pol is None or ex_pol.get("origin") != policy_obj.get("origin") or not existing.dest:
                            existing = None
                        else:
                            validate_policy_path(policy_obj, existing.dest)
                    except DownloadError:
                        existing = None
                if existing is not None:
                    if existing.status in (Status.ACTIVE, Status.QUEUED):
                        if policy == "error":
                            raise DownloadError(f"duplicate URL already {existing.status.value}: {url}")
                        setattr(existing, "_duplicate", True)
                        setattr(existing, "_duplicate_action", f"existing_{existing.status.value}")
                        return existing
                    if existing.status == Status.COMPLETED:
                        file_exists = bool(existing.dest and os.path.exists(existing.dest))
                        if file_exists:
                            if policy == "error":
                                raise DownloadError(f"duplicate URL already completed: {url}")
                            if policy in ("smart", "skip", "resume"):
                                setattr(existing, "_duplicate", True)
                                setattr(existing, "_duplicate_action", "already_completed")
                                return existing
                            if policy == "overwrite":
                                self.remove(existing.id, purge=True)
                        elif policy == "overwrite":
                            self.remove(existing.id, purge=False)
                        elif policy in ("smart", "resume"):
                            # File disappeared from disk; clean stale record or re-queue same ID
                            self.remove(existing.id, purge=False)
                        elif policy == "skip":
                            setattr(existing, "_duplicate", True)
                            setattr(existing, "_duplicate_action", "existing_completed_missing")
                            return existing
                    elif existing.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                        if policy == "error":
                            raise DownloadError(f"duplicate URL already exists ({existing.status.value}): {url}")
                        if policy in ("smart", "resume"):
                            fields: dict = {}
                            if connections is not None and int(connections) != existing.connections:
                                fields["connections"] = max(1, int(connections))
                            if speed_limit and int(speed_limit) != existing.speed_limit:
                                fields["speed_limit"] = max(0, int(speed_limit))
                            if queue and queue != "default" and queue != existing.queue:
                                fields["queue"] = queue
                            if priority and priority != existing.priority:
                                fields["priority"] = int(priority)
                            if backend and backend != "auto" and backend != existing.backend:
                                fields["backend"] = backend
                            if fields:
                                self.store.update_job_fields(existing.id, **fields)
                            self.resume(existing.id)
                            resumed = self.get(existing.id) or existing
                            setattr(resumed, "_duplicate", True)
                            setattr(resumed, "_duplicate_action", "resumed")
                            return resumed
                        if policy == "skip":
                            setattr(existing, "_duplicate", True)
                            setattr(existing, "_duplicate_action", f"existing_{existing.status.value}")
                            return existing
                        if policy == "overwrite":
                            self.remove(existing.id, purge=True)

        explicit_fn = bool(filename and str(filename).strip())
        info_filename = str(filename).strip() if explicit_fn else ""
        if not info_filename:
            path_name = os.path.basename(urlparse(url).path.rstrip("/"))
            info_filename = sanitize_filename(unquote(path_name) or "download")
        else:
            info_filename = sanitize_filename(info_filename)

        q = self._queue(queue or "default")
        cat = category or (categorize(info_filename) if self.auto_categorize else None)
        if policy_obj is not None:
            base_dir = dest_dir
            out_dir = base_dir
        else:
            base_dir = dest_dir or (q.default_dir if q and q.default_dir else None) or self.download_dir
            if self.auto_categorize and cat and not dest_dir:
                out_dir = category_dir(cat, base_dir)
            else:
                out_dir = base_dir
        os.makedirs(out_dir, exist_ok=True)
        with self._lock:
            if policy == "overwrite":
                dest = os.path.join(out_dir, info_filename)
                # If an active/queued/paused job holds this dest, fall back to unique dest.
                norm = os.path.normcase(os.path.abspath(dest))
                conflict = any(
                    j.dest and os.path.normcase(os.path.abspath(j.dest)) == norm
                    and j.status in (Status.QUEUED, Status.ACTIVE, Status.PAUSED)
                    for j in self.store.list_jobs()
                )
                if conflict:
                    dest = self._unique_dest(out_dir, info_filename)
                else:
                    for p in (dest, dest + ".part", dest + ".opendl"):
                        if os.path.isfile(p):
                            try:
                                os.remove(p)
                            except OSError:
                                pass
                    for d_suf in (".opendl-parts", ".hls-parts"):
                        if os.path.isdir(dest + d_suf):
                            shutil.rmtree(dest + d_suf, ignore_errors=True)
            else:
                dest = self._unique_dest(out_dir, info_filename)

            job_meta = {**(meta or {}), **({"mirrors": mirrors} if mirrors else {})}
            if explicit_fn:
                job_meta["explicit_filename"] = True
            if dest_dir:
                job_meta["explicit_dest_dir"] = True
            if category:
                job_meta["explicit_category"] = True
            if policy_obj is not None:
                validate_policy_path(policy_obj, dest)
            job = Job(
                url=url, filename=os.path.basename(dest), dest=dest, status=Status.QUEUED,
                priority=priority, queue=queue or "default", protocol=protocol,
                backend=backend or self.backend, total=0,
                connections=max(1, int(connections)) if connections else self.default_connections,
                speed_limit=max(0, int(speed_limit)), retries=retries, checksum_type=checksum_type,
                checksum=checksum, category=cat, schedule_id=schedule_id,
                meta=job_meta, origin_policy=policy_obj,
            )
            self.store.upsert_job(job)
            self._wake_event.set()
        self._emit("job.queued", job)
        setattr(job, "_duplicate", False)
        setattr(job, "_duplicate_action", "queued")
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
        on_duplicate: str = "rename",
    ):
        if src.lower().startswith("file://"):
            from .store import file_uri_to_path
            src = file_uri_to_path(src)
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
            norm_src = os.path.normcase(os.path.abspath(src))
            norm_dest = os.path.normcase(os.path.abspath(dest))
            same_file = norm_src == norm_dest
            if not same_file and on_duplicate != "overwrite" and self._dest_taken(dest):
                dest = self._unique_dest(out_dir, name)
                norm_dest = os.path.normcase(os.path.abspath(dest))
            copied = False
            if norm_src != norm_dest:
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
                from ..extras import notify
                notify("completed", f"downloaded {job.filename}", webhook=webhook, job_id=job.id, dest=job.dest)
            except Exception:
                pass
        return job

    def add_batch(self, urls: list, **kw) -> list:
        return [self.add(u, **kw) for u in urls if u and u.strip() and not u.strip().startswith("#")]

    # ---------------- lifecycle ----------------
    def _start_dispatcher_locked(self) -> None:
        self._started = True
        self._passive = False
        self._global_stop.clear()
        self._wake_event.set()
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

    def _standby_loop(self) -> None:
        while not self._global_stop.is_set() and self._passive:
            self._global_stop.wait(1.5)
            if self._global_stop.is_set() or not self._passive:
                return
            with self._lock:
                if self._started or not self._passive or self._global_stop.is_set():
                    return
                try:
                    self._worker_lock.acquire()
                except OSError:
                    continue
                try:
                    self._start_dispatcher_locked()
                    return
                except Exception:
                    self._started = False
                    self._worker_lock.release()
                    return

    def start(self, *, allow_passive: bool = False) -> bool:
        with self._lock:
            if self._started:
                return True
            try:
                self._worker_lock.acquire()
            except OSError as exc:
                if not allow_passive:
                    raise RuntimeError(
                        f"another OpenDL manager is already dispatching jobs for {self.db_path}"
                    ) from exc
                self._passive = True
                self._global_stop.clear()
                if self._standby_thread is None or not self._standby_thread.is_alive():
                    self._standby_thread = threading.Thread(target=self._standby_loop, daemon=True)
                    self._standby_thread.start()
                return False
            try:
                self._start_dispatcher_locked()
            except Exception:
                self._started = False
                self._worker_lock.release()
                raise
            return True

    def stop(self) -> None:
        with self._lock:
            self._started = False
            self._passive = False
            self._global_stop.set()
            self._wake_event.set()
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
        if self._standby_thread:
            self._standby_thread.join(timeout=2)
        end = time.time() + 10
        while time.time() < end:
            with self._lock:
                if not self._active:
                    break
            time.sleep(0.05)
        self._sleep_inhibitor.release()
        self._worker_lock.release()

    def _update_sleep_inhibitor(self) -> None:
        with self._lock:
            active_n = len(self._active)
            non_res_n = len(self._non_resumable_jobs & self._active)
            mode = self.prevent_sleep
        self._sleep_inhibitor.update(mode=mode, active_count=active_n, non_resumable_count=non_res_n)

    def _sync_config_from_store(self) -> None:
        """Reload settings if another process (e.g. `opendl web` + `opendl-mcp`) updated them."""
        try:
            rev = int(self.store.get_setting("_settings_rev", 0) or 0)
        except Exception:
            return
        if rev <= self._seen_settings_rev:
            return
        with self._lock:
            self._seen_settings_rev = rev
            default = self.store.get_queue("default")
            if default is not None:
                self.max_concurrent = max(1, int(default.concurrency))
            s = self.store.list_settings()
            if "speed_limit" in s:
                self.speed_limit = max(0, int(s["speed_limit"] or 0))
                self._global_limiter.set_rate(self.speed_limit)
            if "default_connections" in s:
                self.default_connections = max(1, int(s["default_connections"] or 4))
            if "backend" in s and s["backend"]:
                self.backend = str(s["backend"])
            if "auto_categorize" in s:
                self.auto_categorize = bool(s["auto_categorize"])
            if "download_dir" in s and s["download_dir"]:
                d = os.path.abspath(os.path.expanduser(str(s["download_dir"])))
                os.makedirs(d, exist_ok=True)
                self.download_dir = d
            if "tui_theme" in s and s["tui_theme"]:
                self.tui_theme = str(s["tui_theme"])
            if "proxy_mode" in s and str(s["proxy_mode"]).lower() in VALID_PROXY_MODES:
                self.proxy_mode = str(s["proxy_mode"]).lower()
            if "proxy_url" in s:
                self.proxy_url = str(self.store.get_setting("proxy_url", "") or "").strip()
            if "duplicate_policy" in s and str(s["duplicate_policy"]).lower() in VALID_DUPLICATE_POLICIES:
                self.duplicate_policy = str(s["duplicate_policy"]).lower()
            if "user_agent" in s:
                self.user_agent = str(s["user_agent"] or "").strip()
            if "max_connections_per_host" in s:
                self.max_connections_per_host = max(0, int(s["max_connections_per_host"] or 0))
            if "max_total_connections" in s:
                self.max_total_connections = max(0, int(s["max_total_connections"] or 0))
            if "traffic_mode" in s and str(s["traffic_mode"]).lower() in VALID_TRAFFIC_MODES:
                self.traffic_mode = str(s["traffic_mode"]).lower()
            if "prev_traffic_mode" in s and str(s["prev_traffic_mode"]).lower() in VALID_TRAFFIC_MODES:
                pv = str(s["prev_traffic_mode"]).lower()
                if pv != "snail":
                    self._prev_traffic_mode = pv
            if "snail_speed_limit" in s:
                self.snail_speed_limit = max(1024, int(s["snail_speed_limit"] or DEFAULT_SNAIL_SPEED_LIMIT))
            if "prevent_sleep" in s and str(s["prevent_sleep"]).lower() in VALID_PREVENT_SLEEP_MODES:
                self.prevent_sleep = str(s["prevent_sleep"]).lower()
            self.connection_governor.update_limits(
                max_per_host=self.max_connections_per_host,
                max_total=self.max_total_connections,
            )
            for qobj in self.store.list_queues():
                qlim = self._queue_limiters.get(qobj.name)
                if qlim is not None:
                    qlim.set_rate(max(0, int(qobj.speed_limit)))
            self._load_domain_rules()

    def _sync_active_jobs(self, touch_hb: bool = True) -> None:
        """Keep DB heartbeats alive and mirror cross-process pause/cancel/resume flags."""
        with self._lock:
            ids = list(self._active)
        for jid in ids:
            try:
                if touch_hb:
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
                        self._wake_event.set()
                elif cur.status == Status.PAUSED:
                    p = self._pause_flags.get(jid)
                    if p and not p.is_set():
                        p.set()
                        self._wake_event.set()
                elif cur.status == Status.ACTIVE:
                    p = self._pause_flags.get(jid)
                    if p and p.is_set():
                        p.clear()
                    lim = self._limiters.get(jid)
                    if lim is not None:
                        want_job_rate = max(0, int(cur.speed_limit or 0))
                        if lim._job.rate != want_job_rate:
                            lim.set_rate(want_job_rate)
                        q = self._queue(cur.queue)
                        if q is not None and lim._queue is not None:
                            qrate = max(0, int(q.speed_limit or 0))
                            if lim._queue.rate != qrate:
                                lim._queue.set_rate(qrate)
                elif cur.status == Status.QUEUED:
                    with self._lock:
                        if jid not in self._releases_on_pause:
                            p = self._pause_flags.get(jid)
                            if p and p.is_set() and self._running_unpaused_count() < self.max_concurrent:
                                in_q = self._queue_active_count(cur.queue)
                                if in_q < self._queue_concurrency(cur.queue):
                                    self.store.set_job_status(jid, Status.ACTIVE, only_if=(Status.QUEUED,))
                                    p.clear()
            except Exception:
                pass

    def _loop(self) -> None:
        last_recover = time.time()
        last_heartbeat = time.time()
        last_sync = time.time()
        while not self._global_stop.is_set():
            try:
                self._sync_config_from_store()
                self._dispatch()
                now = time.time()
                if now - last_sync >= 0.5:
                    do_hb = (now - last_heartbeat >= 10.0)
                    self._sync_active_jobs(touch_hb=do_hb)
                    last_sync = now
                    if do_hb:
                        last_heartbeat = now
                if now - last_recover > 60:
                    n = self.store.recover_unfinished(self.worker_id, stale_after=300.0)
                    if n:
                        self._emit("recovered", data={"count": n})
                    last_recover = now
            except Exception:
                _log.debug("dispatcher loop iteration failed", exc_info=True)
            self._wake_event.wait(0.2)
            self._wake_event.clear()

    def _queue_concurrency(self, name: str) -> int:
        q = self.store.get_queue(name)
        return max(1, q.concurrency) if q else self.max_concurrent

    def _queue_active_count(self, queue_name: str) -> int:
        in_q = 0
        for jid in self._active:
            p = self._pause_flags.get(jid)
            s = self._stop_flags.get(jid)
            if (p is not None and p.is_set()) or (s is not None and s.is_set()):
                continue
            aj = self.store.get_job(jid)
            if aj is not None and aj.queue == queue_name:
                in_q += 1
        return in_q

    def _running_unpaused_count(self) -> int:
        cnt = 0
        for jid in self._active:
            p = self._pause_flags.get(jid)
            s = self._stop_flags.get(jid)
            if (p is not None and p.is_set()) or (s is not None and s.is_set()):
                continue
            cnt += 1
        return cnt

    def _engine_releases_on_pause(self, engine, has_mirrors: bool = False) -> bool:
        if has_mirrors and getattr(engine, "name", "") == "http":
            return True
        if getattr(engine, "releases_on_pause", False):
            return True
        params = inspect.signature(engine.download).parameters
        return "release_on_pause" in params

    def _policy_origin_active_count(self, origin: str) -> int:
        cnt = 0
        for jid in self._active:
            p = self._pause_flags.get(jid)
            s = self._stop_flags.get(jid)
            if (p is not None and p.is_set()) or (s is not None and s.is_set()):
                continue
            aj = self.store.get_job(jid)
            if aj is not None:
                apol = effective_origin_policy(aj)
                if apol is not None and apol.get("origin") == origin:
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
                if self._queue_active_count(job.queue) >= self._queue_concurrency(job.queue):
                    continue
                jpol = effective_origin_policy(job)
                if jpol is not None and jpol.get("max_concurrent"):
                    if self._policy_origin_active_count(str(jpol.get("origin") or "mcp")) >= int(jpol["max_concurrent"]):
                        continue
                if not self.store.claim_job(job.id, self.worker_id):
                    continue
                try:
                    engine = self._pick_engine(job)
                except DownloadError as exc:
                    self.store.set_job_status(
                        job.id, Status.FAILED, error=str(exc), finished=time.time(),
                        speed=0.0, clear_worker=True,
                    )
                    self._emit("job.failed", job, data={"error": str(exc)})
                    continue
                mirrors = job.meta.get("mirrors", []) if isinstance(job.meta, dict) else []
                if self._engine_releases_on_pause(engine, bool(mirrors)):
                    self._releases_on_pause.add(job.id)
                else:
                    self._releases_on_pause.discard(job.id)
                # Create control flags before starting the worker thread (eliminates cancel race).
                self._pause_flags[job.id] = threading.Event()
                self._stop_flags[job.id] = threading.Event()
                self._active.add(job.id)
            t = threading.Thread(target=self._run_job, args=(job.id,), kwargs={"already_claimed": True}, daemon=True)
            t.start()

    # ---------------- run ----------------
    def pick_engine(self, job: Job):
        """Public engine selection (used by integrations such as MCP)."""
        return self._pick_engine(job)

    def _pick_engine(self, job: Job):
        pol = effective_origin_policy(job)
        backend = (job.backend or "auto").lower()
        if pol is not None:
            backend = validate_policy_backend(pol, backend)
        if backend == "auto":
            from ..engine.hls import is_hls_url
            if job.protocol in CORE_PROTOCOLS and is_hls_url(job.url) and (pol is None or "hls" in (pol.get("allowed_backends") or [])):
                backend = "hls"
            elif job.protocol in CORE_PROTOCOLS:
                backend = "http"
            elif aria2c_available() and (pol is None or "aria2" in (pol.get("allowed_backends") or [])):
                backend = "aria2"
            else:
                backend = "http"
        if pol is not None:
            backend = validate_policy_backend(pol, backend)
        if backend in ("http", "native"):
            from ..engine.http import HttpEngine
            return HttpEngine()
        if backend == "hls":
            from ..engine.hls import HlsEngine
            return HlsEngine()
        if backend == "aria2":
            from ..engine.aria2 import Aria2Engine
            return Aria2Engine()
        if backend in ("ytdlp", "yt-dlp"):
            from ..engine.ytdlp import YtDlpEngine
            return YtDlpEngine()
        if backend in ("qbittorrent", "qb"):
            from ..engine.qbittorrent import QBittorrentEngine
            return QBittorrentEngine()
        from ..engine.http import HttpEngine
        return HttpEngine()

    def _effective_redirect_guard(self, job: Job):
        guards = []
        if self.redirect_guard is not None:
            guards.append(self.redirect_guard)
        pol = effective_origin_policy(job)
        if pol is not None:
            guards.append(policy_redirect_guard(pol))
        if not guards:
            return None
        if len(guards) == 1:
            return guards[0]

        def _combined_guard(u: str) -> bool:
            return all(g(u) for g in guards)

        return _combined_guard

    def _call_engine_download(self, engine, url: str, dest: str, kw: dict, extra_kw: dict) -> str:
        """Pass optional extra kwargs only when supported by the engine's `download` signature."""
        params = inspect.signature(engine.download).parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        call_kw = dict(kw)
        for k, v in extra_kw.items():
            if v is not None and (has_varkw or k in params):
                call_kw[k] = v
        return engine.download(url, dest, **call_kw)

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
            with self._lock:
                if job.status == Status.CANCELED or stop.is_set():
                    if job.status != Status.CANCELED:
                        self.store.set_job_status(
                            job_id, Status.CANCELED, error="canceled",
                            finished=time.time(), speed=0.0, clear_worker=True,
                        )
                    return
                if job.status == Status.PAUSED or pause.is_set():
                    if job.status != Status.PAUSED:
                        self.store.set_job_status(job_id, Status.PAUSED, speed=0.0, clear_worker=True, only_if=(Status.ACTIVE,))
                    return
                if job.status != Status.ACTIVE:
                    return
                now_ts = time.time()
                session_start = now_ts
                if not job.started:
                    job.started = now_ts
                job.error = None
                # If partial files disappeared from disk before resume, reset stale downloaded counter.
                if (
                    job.downloaded > 0
                    and job.dest
                    and not os.path.exists(job.dest)
                    and not os.path.exists(job.dest + ".part")
                    and not os.path.isdir(job.dest + ".opendl-parts")
                ):
                    job.downloaded = 0
                    self.store.update_job_fields(job_id, started=job.started, downloaded=0, error=None)
                else:
                    self.store.update_job_fields(job_id, started=job.started, error=None)
            self._update_sleep_inhibitor()
            self._emit("job.started", job)

            session_retries = [0]

            def _merge_session_stats(target_job: Job, end_ts: Optional[float] = None) -> None:
                if not isinstance(target_job.meta, dict):
                    target_job.meta = {}
                prev_el = float(target_job.meta.get("elapsed_seconds") or 0.0)
                dt_sess = max(0.0, (end_ts or time.time()) - session_start)
                target_job.meta["elapsed_seconds"] = round(prev_el + dt_sess, 3)
                if session_retries[0] > 0:
                    prev_rc = int(target_job.meta.get("retry_count") or 0)
                    target_job.meta["retry_count"] = prev_rc + session_retries[0]

            def on_retry_cb(_attempt, _err):
                session_retries[0] += 1

            job_policy = effective_origin_policy(job)
            if job_policy is not None:
                validate_policy_url(job_policy, job.url)
                validate_policy_caps(job_policy, connections=job.connections, retries=job.retries)
                if not job.dest:
                    raise DownloadError("job missing destination under origin policy")
                validate_policy_path(job_policy, job.dest)
                check_policy_disk_budget(job_policy, job.dest, projected_bytes=job.total, exclude_path=job.dest)

            engine = self._pick_engine(job)
            mirrors = job.meta.get("mirrors", []) if isinstance(job.meta, dict) else []
            if job_policy is not None and mirrors:
                for murl in mirrors:
                    validate_policy_url(job_policy, murl)
            with self._lock:
                if self._engine_releases_on_pause(engine, bool(mirrors)):
                    self._releases_on_pause.add(job_id)
                else:
                    self._releases_on_pause.discard(job_id)
            eff_guard = self._effective_redirect_guard(job)
            eff_auth = self.auth if (job_policy is None or job_policy.get("allow_stored_auth")) else None
            base_headers = {"User-Agent": self.user_agent} if self.user_agent else None
            probe_info = None

            req_method = "GET"
            req_post_data = None
            req_browser_headers = False
            if isinstance(job.meta, dict):
                if job.meta.get("method"):
                    req_method = str(job.meta.get("method")).strip().upper()
                if job.meta.get("post_data") is not None:
                    req_post_data = job.meta.get("post_data")
                    if req_method == "GET":
                        req_method = "POST"
                req_browser_headers = bool(job.meta.get("browser_headers"))
                req_referer = job.meta.get("referer")
                if isinstance(req_referer, str):
                    ref_s = req_referer.strip()
                    if ref_s and "\r" not in ref_s and "\n" not in ref_s and ref_s.lower().startswith(("http://", "https://")):
                        if base_headers is None:
                            base_headers = {}
                        base_headers["Referer"] = ref_s
                req_ua = job.meta.get("user_agent")
                if isinstance(req_ua, str):
                    ua_s = req_ua.strip()
                    if ua_s and "\r" not in ua_s and "\n" not in ua_s and "\x00" not in ua_s:
                        if base_headers is None:
                            base_headers = {}
                        base_headers["User-Agent"] = ua_s
                if job_policy is None:
                    req_cookie = job.meta.get("cookie")
                    if isinstance(req_cookie, str):
                        ck_s = req_cookie.strip()
                        if ck_s and "\r" not in ck_s and "\n" not in ck_s and "\x00" not in ck_s:
                            if base_headers is None:
                                base_headers = {}
                            base_headers["Cookie"] = ck_s
            if req_method == "POST" and job_policy is not None and not job_policy.get("allow_post"):
                raise DownloadError("POST downloads are disabled under this origin policy")

            # Lazy probe inside worker (only for real HttpEngine GET when filename wasn't explicitly set and no partial exists).
            late_skipped_path: Optional[str] = None
            if (
                type(engine).__name__ == "HttpEngine"
                and req_method == "GET"
                and job.protocol in CORE_PROTOCOLS
                and isinstance(job.meta, dict)
                and not job.meta.get("explicit_filename")
                and job.dest
                and not os.path.exists(job.dest + ".part")
                and not os.path.exists(job.dest + ".opendl")
            ):
                try:
                    pinfo = probe(
                        job.url, headers=base_headers, timeout=15,
                        redirect_guard=eff_guard, auth=eff_auth,
                        proxy_mode=self.proxy_mode, proxy_url=self.proxy_url,
                        retries=min(1, max(0, int(job.retries))),
                    )
                    if pinfo.blocked_redirect:
                        raise DownloadError(f"blocked redirect: {pinfo.blocked_redirect}")
                    if stop.is_set():
                        raise DownloadError("canceled")
                    if pause.is_set():
                        raise DownloadPaused("paused")
                    if pinfo.size < 0 and not pinfo.supports_ranges and not pinfo.filename:
                        # Opaque probe (e.g. HEAD rejected): let HttpEngine use single-GET warm_stream directly.
                        probe_info = None
                    else:
                        probe_info = pinfo
                    with self._lock:
                        if not pinfo.supports_ranges:
                            self._non_resumable_jobs.add(job_id)
                        else:
                            self._non_resumable_jobs.discard(job_id)
                    self._update_sleep_inhibitor()
                    changed = False
                    if pinfo.size > 0 and pinfo.size != job.total:
                        job.total = pinfo.size
                        changed = True
                    if job_policy is not None and pinfo.size > 0:
                        check_policy_disk_budget(job_policy, job.dest, projected_bytes=pinfo.size, exclude_path=job.dest)
                    if pinfo.filename:
                        new_fn = sanitize_filename(pinfo.filename)
                        if new_fn and new_fn != job.filename:
                            q = self._queue(job.queue)
                            explicit_dir = job.meta.get("explicit_dest_dir") or (job_policy is not None)
                            explicit_cat = job.meta.get("explicit_category")
                            new_cat = job.category if explicit_cat else (categorize(new_fn) if self.auto_categorize else job.category)
                            if explicit_dir:
                                new_out_dir = os.path.dirname(job.dest)
                            else:
                                base_dir = (q.default_dir if q and q.default_dir else None) or self.download_dir
                                new_out_dir = category_dir(new_cat, base_dir) if (self.auto_categorize and new_cat) else base_dir
                            os.makedirs(new_out_dir, exist_ok=True)
                            new_fn = fit_path_for_os(new_out_dir, new_fn)
                            candidate_path = os.path.join(new_out_dir, new_fn)
                            eff_dp = (
                                str(job.meta.get("duplicate_policy") or "").strip().lower()
                                if isinstance(job.meta, dict) else ""
                            ) or self.duplicate_policy
                            if os.path.exists(candidate_path) and eff_dp == "skip" and os.path.isfile(candidate_path):
                                if job_policy is not None:
                                    validate_policy_path(job_policy, candidate_path)
                                job.dest = candidate_path
                                job.filename = new_fn
                                job.category = new_cat
                                late_skipped_path = candidate_path
                                changed = True
                            elif os.path.exists(candidate_path) and eff_dp == "error":
                                raise DownloadError(f"duplicate destination file already exists: {candidate_path}")
                            elif eff_dp == "overwrite":
                                if job_policy is not None:
                                    validate_policy_path(job_policy, candidate_path)
                                with self._lock:
                                    taken_now = self._active_dests_set(exclude_job_id=job_id)
                                    norm_cand = os.path.normcase(os.path.abspath(candidate_path))
                                    if norm_cand in taken_now:
                                        candidate_path = self._unique_dest(new_out_dir, new_fn, active_dests=taken_now)
                                    self._reserved_dests[job_id] = os.path.normcase(os.path.abspath(candidate_path))
                                job.dest = candidate_path
                                job.filename = os.path.basename(candidate_path)
                                job.category = new_cat
                                changed = True
                            else:
                                renamed_for_conflict = False
                                with self._lock:
                                    new_dest = self._unique_dest(new_out_dir, new_fn, exclude_job_id=job_id)
                                    self._reserved_dests[job_id] = os.path.normcase(os.path.abspath(new_dest))
                                    renamed_for_conflict = (os.path.basename(new_dest) != new_fn)
                                if job_policy is not None:
                                    validate_policy_path(job_policy, new_dest)
                                job.dest = new_dest
                                job.filename = os.path.basename(new_dest)
                                job.category = new_cat
                                changed = True
                                if renamed_for_conflict:
                                    self._emit(
                                        "job.renamed", job,
                                        data={"reason": "existing file preserved", "filename": job.filename},
                                    )
                    if changed:
                        with self._lock:
                            cur_chk = self.store.get_job(job_id)
                            if cur_chk is None:
                                return
                            if stop.is_set() or cur_chk.status == Status.CANCELED:
                                raise DownloadError("canceled")
                            if pause.is_set() or cur_chk.status in (Status.PAUSED, Status.QUEUED):
                                raise DownloadPaused("paused")
                            self.store.update_job_fields(
                                job_id,
                                total=job.total,
                                dest=job.dest,
                                filename=job.filename,
                                category=job.category,
                            )
                except (DownloadError, DownloadPaused):
                    raise
                except Exception:
                    probe_info = None

            if late_skipped_path is None and job.dest:
                part_have = os.path.getsize(job.dest + ".part") if os.path.exists(job.dest + ".part") else 0
                need_bytes = max(0, int(job.total or 0) - part_have)
                ok_sp, sp_err = check_disk_space_and_writable(
                    os.path.dirname(job.dest) or self.download_dir,
                    required_bytes=need_bytes,
                )
                if not ok_sp:
                    raise DownloadError(sp_err or "destination directory unavailable")

            if stop.is_set():
                raise DownloadError("canceled")
            if pause.is_set():
                raise DownloadPaused("paused")

            job_limiter = RateLimiter(max(0, int(job.speed_limit or 0)))
            queue_limiter = self._queue_limiter(job.queue)
            limiter = _JobLimiter(job_limiter, self._global_limiter, queue_limiter)
            with self._lock:
                self._limiters[job_id] = limiter

            t0 = time.time()
            last = {"t": t0, "n": job.downloaded}

            def on_probe_cb(info):
                if info is not None:
                    with self._lock:
                        if not getattr(info, "supports_ranges", True):
                            self._non_resumable_jobs.add(job_id)
                        else:
                            self._non_resumable_jobs.discard(job_id)
                    self._update_sleep_inhibitor()
                if info and info.size > 0 and info.size != job.total:
                    job.total = info.size
                    try:
                        self.store.update_progress(job_id, job.downloaded, job.total, job.speed, self.worker_id)
                    except Exception:
                        pass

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
            budget_lock = threading.Lock()
            budget_accum = [0]

            def _policy_budget_check(cur_total_done: int, delta: int) -> None:
                if job_policy is None:
                    return
                with budget_lock:
                    budget_accum[0] += max(0, int(delta))
                    should_check = (delta == 0) or (budget_accum[0] >= 262144)
                    if should_check:
                        budget_accum[0] = 0
                if should_check:
                    check_policy_disk_budget(
                        job_policy, job.dest, projected_bytes=cur_total_done, exclude_path=job.dest
                    )

            kw = dict(
                connections=job.connections,
                speed_limit=limiter.rate,
                retries=job.retries,
                progress=progress,
                stop_event=stop,
                pause_event=pause,
                checksum_type=job.checksum_type,
                checksum=job.checksum,
                redirect_guard=eff_guard,
                limiter=limiter,
                domain_limiter=self.domain_limiter,
                auth=eff_auth,
            )
            def on_telemetry_cb(snap: dict) -> None:
                if isinstance(snap, dict):
                    with self._lock:
                        self._live_telemetry[job_id] = snap

            def on_speed_hook_cb(fn) -> None:
                with self._lock:
                    if fn is None:
                        self._live_speed_hooks.pop(job_id, None)
                    else:
                        self._live_speed_hooks[job_id] = fn

            allow_url_change = bool(isinstance(job.meta, dict) and job.meta.get("url_refreshed"))
            allow_html = bool(isinstance(job.meta, dict) and job.meta.get("allow_html"))

            extra_kw = {
                "proxy_mode": self.proxy_mode,
                "proxy_url": self.proxy_url,
                "headers": base_headers,
                "probe_info": probe_info,
                "release_on_pause": True,
                "on_probe": on_probe_cb,
                "on_retry": on_retry_cb,
                "on_telemetry": on_telemetry_cb,
                "on_speed_hook": on_speed_hook_cb,
                "allow_url_change": allow_url_change,
                "allow_html": allow_html,
                "connection_governor": self.connection_governor,
                "job_id": job.id,
                "method": req_method if req_method != "GET" else None,
                "post_data": req_post_data,
                "browser_headers": True if req_browser_headers else None,
            }
            if job_policy is not None:
                extra_kw["max_bytes"] = job_policy.get("max_bytes_per_job")
                extra_kw["byte_budget_check"] = _policy_budget_check
            if (
                engine.name == "aria2"
                and (job_policy is None or job_policy.get("allow_aria2_args"))
                and isinstance(job.meta, dict)
                and job.meta.get("aria2_args")
            ):
                extra_kw["aria2_args"] = job.meta["aria2_args"]
            if late_skipped_path is not None:
                out_path = late_skipped_path
            elif mirrors and engine.name == "http":
                try:
                    out_path = self._call_engine_download(
                        engine, job.url, job.dest, kw, {**extra_kw, "mirrors": list(mirrors)}
                    )
                except (DownloadPaused, ChecksumMismatchError):
                    raise
                except Exception:
                    if stop.is_set() or pause.is_set():
                        raise
                    # Primary unreachable/failed: fall back to sequential mirror failover (dropping stale probe_info).
                    from ..extras import download_with_mirrors
                    _sig_params = inspect.signature(engine.download).parameters
                    _has_vk = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in _sig_params.values())
                    fb_extra = {
                        k: v for k, v in extra_kw.items()
                        if v is not None and k != "probe_info" and (_has_vk or k in _sig_params)
                    }
                    out_path = download_with_mirrors(engine, list(mirrors), job.dest, **{**kw, **fb_extra})
            else:
                out_path = self._call_engine_download(engine, job.url, job.dest, kw, extra_kw)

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
            if cur.status == Status.PAUSED or pause.is_set():
                raise DownloadPaused("paused")

            job = cur
            actual = os.path.abspath(out_path or job.dest)
            if not actual or not os.path.exists(actual):
                raise DownloadError(f"engine reported success but output is missing: {actual}")
            job.dest = actual
            job.filename = os.path.basename(actual)
            if job.checksum and engine.name != "http" and os.path.isfile(actual):
                got = file_checksum(actual, job.checksum_type)
                if got.lower() != job.checksum.lower():
                    qpath = quarantine_file(actual, actual, actual_hash=got)
                    raise ChecksumMismatchError(
                        f"checksum mismatch ({job.checksum_type}): got {got}, expected {job.checksum}; quarantined at {qpath}",
                        quarantine_path=qpath,
                        checksum_type=job.checksum_type,
                        actual=got,
                        expected=job.checksum,
                    )

            job.downloaded = _path_size(actual)
            if not job.total:
                job.total = job.downloaded

            pp = (
                job.meta.get("post_process")
                if isinstance(job.meta, dict) and (job_policy is None or job_policy.get("allow_post_process"))
                else None
            )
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

            if job_policy is not None:
                validate_policy_path(job_policy, actual)

            with self._lock:
                if job_id in self._removed:
                    return
                cur_final = self.store.get_job(job_id)
                if cur_final is None or cur_final.status == Status.CANCELED or stop.is_set():
                    return
                job.status = Status.COMPLETED
                job.finished = time.time()
                _merge_session_stats(job, job.finished)
                job.speed = 0.0
                job.error = None
                job.worker = None
                job.heartbeat = 0.0
                self.store.upsert_job(job)
            self._emit("job.completed", job)
            if job_policy is None or job_policy.get("allow_hooks"):
                self._run_queue_events(job.queue, "on_success", job)
            webhook = (
                job.meta.get("webhook")
                if isinstance(job.meta, dict) and (job_policy is None or job_policy.get("allow_hooks"))
                else None
            )
            if webhook:
                try:
                    from ..extras import notify
                    notify("completed", f"downloaded {job.filename}", webhook=webhook, job_id=job.id, dest=job.dest)
                except Exception:
                    pass
        except DownloadPaused:
            with self._lock:
                if job_id in self._removed:
                    return
                cur = self.store.get_job(job_id)
                if not cur:
                    return
                if stop.is_set() or cur.status == Status.CANCELED:
                    cur.status = Status.CANCELED
                    cur.error = "canceled"
                    cur.finished = time.time()
                    _merge_session_stats(cur, cur.finished)
                    cur.speed = 0.0
                    cur.worker = None
                    cur.heartbeat = 0.0
                    self.store.upsert_job(cur)
                    self._emit("job.canceled", cur)
                elif cur.status != Status.QUEUED:
                    # Preserve QUEUED if resume() was called concurrently while worker was stopping.
                    cur.status = Status.PAUSED
                    cur.downloaded = job.downloaded if job.downloaded > 0 else cur.downloaded
                    if job.total > 0:
                        cur.total = job.total
                    _merge_session_stats(cur)
                    cur.error = None
                    cur.speed = 0.0
                    cur.worker = None
                    cur.heartbeat = 0.0
                    self.store.upsert_job(cur)
                else:
                    # Yielded back to QUEUED (e.g., preempted by a higher-priority job): keep progress & stats.
                    cur.downloaded = job.downloaded if job.downloaded > 0 else cur.downloaded
                    if job.total > 0:
                        cur.total = job.total
                    _merge_session_stats(cur)
                    cur.speed = 0.0
                    cur.worker = None
                    cur.heartbeat = 0.0
                    self.store.upsert_job(cur)
        except Exception as e:  # noqa
            with self._lock:
                if job_id in self._removed:
                    return
                cur_err = self.store.get_job(job_id)
                if cur_err:
                    if cur_err.status == Status.QUEUED:
                        cur_err.downloaded = job.downloaded if job.downloaded > 0 else cur_err.downloaded
                        if job.total > 0:
                            cur_err.total = job.total
                        _merge_session_stats(cur_err)
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                    elif cur_err.status == Status.CANCELED:
                        cur_err.error = cur_err.error or "canceled"
                        cur_err.finished = cur_err.finished or time.time()
                        _merge_session_stats(cur_err, cur_err.finished)
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                    elif cur_err.status == Status.PAUSED or pause.is_set():
                        cur_err.status = Status.PAUSED
                        cur_err.downloaded = job.downloaded if job.downloaded > 0 else cur_err.downloaded
                        if job.total > 0:
                            cur_err.total = job.total
                        _merge_session_stats(cur_err)
                        cur_err.error = None
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                    elif stop.is_set() and job_id not in self._explicit_cancels and self._global_stop.is_set():
                        # Graceful daemon/TUI shutdown: return job to QUEUED for restart-resume.
                        cur_err.status = Status.QUEUED
                        cur_err.downloaded = job.downloaded if job.downloaded > 0 else cur_err.downloaded
                        if job.total > 0:
                            cur_err.total = job.total
                        _merge_session_stats(cur_err)
                        cur_err.error = None
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                    elif stop.is_set():
                        cur_err.status = Status.CANCELED
                        cur_err.error = "canceled"
                        cur_err.finished = time.time()
                        _merge_session_stats(cur_err, cur_err.finished)
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                        self._emit("job.canceled", cur_err)
                        self._run_queue_events(cur_err.queue, "on_stop", cur_err)
                    else:
                        cur_err.status = Status.FAILED
                        cur_err.downloaded = job.downloaded if job.downloaded > 0 else cur_err.downloaded
                        if job.total > 0:
                            cur_err.total = job.total
                        cur_err.error = str(e)
                        cur_err.finished = time.time()
                        _merge_session_stats(cur_err, cur_err.finished)
                        if isinstance(e, ChecksumMismatchError):
                            if not isinstance(cur_err.meta, dict):
                                cur_err.meta = {}
                            qmeta = {
                                "path": e.quarantine_path,
                                "checksum_type": e.checksum_type,
                                "expected": e.expected,
                                "actual": e.actual,
                                "quarantined_at": cur_err.finished,
                            }
                            cur_err.meta["quarantine"] = qmeta
                        cur_err.speed = 0.0
                        cur_err.worker = None
                        cur_err.heartbeat = 0.0
                        self.store.upsert_job(cur_err)
                        if isinstance(e, ChecksumMismatchError):
                            self._emit("job.quarantined", cur_err, data=cur_err.meta["quarantine"])
                        self._emit("job.failed", cur_err, data={"error": str(e)})
                        self._run_queue_events(cur_err.queue, "on_stop", cur_err)
        finally:
            removed_dest = None
            with self._lock:
                was_removed = job_id in self._removed
                self._active.discard(job_id)
                self._non_resumable_jobs.discard(job_id)
                self._releases_on_pause.discard(job_id)
                self._pause_flags.pop(job_id, None)
                self._stop_flags.pop(job_id, None)
                self._explicit_cancels.discard(job_id)
                self._limiters.pop(job_id, None)
                self._live_speed_hooks.pop(job_id, None)
                self._live_telemetry.pop(job_id, None)
                self._reserved_dests.pop(job_id, None)
                self._removed.discard(job_id)
                if was_removed or self.store.get_job(job_id) is None:
                    removed_dest = locals().get("job").dest if "job" in locals() and locals().get("job") else None
            if removed_dest:
                norm_d = os.path.normcase(os.path.abspath(removed_dest))
                still_used = any(
                    j.dest and os.path.normcase(os.path.abspath(j.dest)) == norm_d
                    for j in self.store.list_jobs()
                )
                if not still_used:
                    for suf in (".part", ".opendl", ".opendl-parts", ".hls-parts"):
                        p = removed_dest + suf
                        if os.path.isdir(p):
                            shutil.rmtree(p, ignore_errors=True)
                        elif os.path.exists(p):
                            try:
                                os.remove(p)
                            except OSError:
                                pass
            self._update_sleep_inhibitor()
            self._wake_event.set()
            self._maybe_queue_empty(job_id)

    def _run_queue_events(self, queue_name: str, kind: str, job: Job):
        pol = effective_origin_policy(job)
        if pol is not None and not pol.get("allow_hooks"):
            return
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

    def missing_files(self) -> list:
        """Return completed jobs whose output file is no longer present on disk."""
        return [j for j in self.store.list_jobs(status=Status.COMPLETED.value) if j.file_missing]

    def pause(self, job_id: str) -> bool:
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status == Status.PAUSED:
                ev = self._pause_flags.get(job_id)
                if ev:
                    ev.set()
                self._wake_event.set()
                return True
            if job.status not in (Status.QUEUED, Status.ACTIVE):
                return False
            ev = self._pause_flags.get(job_id)
            if ev:
                ev.set()
            if self.store.set_job_status(
                job_id, Status.PAUSED, speed=0.0,
                clear_worker=(job_id not in self._active),
                only_if=(Status.QUEUED, Status.ACTIVE),
            ):
                job.status = Status.PAUSED
                job.speed = 0.0
                self._wake_event.set()
                self._emit("job.paused", job)
                return True
            cur = self.store.get_job(job_id)
            if cur is not None and cur.status == Status.PAUSED:
                self._wake_event.set()
                return True
            return False

    def resume(self, job_id: str) -> bool:
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status not in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                return False
            if self.store.set_job_status(
                job_id, Status.QUEUED, clear_error=True, clear_finished=True,
                speed=0.0, clear_worker=True,
                only_if=(Status.PAUSED, Status.FAILED, Status.CANCELED),
            ):
                if job_id not in self._active:
                    ev = self._pause_flags.get(job_id)
                    if ev:
                        ev.clear()
                updated = self.store.get_job(job_id) or job
                self._wake_event.set()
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
            self._wake_event.set()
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
        if purge and isinstance(job.meta, dict):
            qinfo = job.meta.get("quarantine")
            qpath = qinfo.get("path") if isinstance(qinfo, dict) else None
            if qpath and os.path.isfile(qpath):
                try:
                    os.remove(qpath)
                except OSError:
                    pass
        if job.dest:
            for suffix in (".part", ".opendl", ".opendl-parts", ".hls-parts"):
                p = job.dest + suffix
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        with self._lock:
            self._live_telemetry.pop(job_id, None)
            self._live_speed_hooks.pop(job_id, None)
            self._reserved_dests.pop(job_id, None)
        self.store.remove_job(job_id)
        return True

    def _notify_live_speed_hooks(self, job_id: Optional[str] = None) -> None:
        with self._lock:
            items = (
                [(job_id, self._live_speed_hooks.get(job_id), self._limiters.get(job_id))]
                if job_id is not None
                else [(jid, fn, self._limiters.get(jid)) for jid, fn in list(self._live_speed_hooks.items())]
            )
        for _jid, fn, lim in items:
            if callable(fn):
                try:
                    eff_rate = int(lim.rate) if lim is not None else int(self.speed_limit)
                    fn(eff_rate)
                except Exception:
                    pass

    def get_transfer_telemetry(self, job_id: str) -> Optional[dict]:
        """Return live in-memory transfer telemetry for an active job, or disk-backed snapshot otherwise."""
        with self._lock:
            live = self._live_telemetry.get(job_id)
            if live is not None:
                return dict(live)
            non_res = job_id in self._non_resumable_jobs
        job = self.store.get_job(job_id)
        if not job:
            return None
        return telemetry_from_disk(
            job.dest,
            total=job.total,
            downloaded=job.downloaded,
            status=job.status.value,
            max_connections=job.connections,
            supports_ranges=(False if non_res else None),
            protocol=job.protocol,
            backend=job.backend,
        )

    def find_orphaned_temp_files(self) -> List[dict[str, Any]]:
        """Scan download_dir for orphaned `.part`/`.opendl`/`.opendl-parts`/`.hls-parts` files."""
        owned = {j.dest for j in self.store.list_jobs() if j.dest}
        return find_orphaned_temp_files(self.download_dir, owned)

    def cleanup_orphaned_temp_files(self) -> dict:
        """Delete orphaned temp files in download_dir and report count + bytes reclaimed."""
        orphans = self.find_orphaned_temp_files()
        removed = 0
        reclaimed = 0
        for item in orphans:
            p = item.get("path")
            if not p:
                continue
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif os.path.exists(p):
                    os.remove(p)
                removed += 1
                reclaimed += int(item.get("size") or 0)
            except OSError:
                pass
        return {"removed": removed, "reclaimed_bytes": reclaimed}

    def set_limit(self, job_id: str, bytes_per_sec: int) -> bool:
        val = max(0, int(bytes_per_sec))
        # Targeted column update: a full-row upsert from a stale snapshot could
        # resurrect a job that was canceled/completed in another process.
        if not self.store.update_job_fields(job_id, speed_limit=val):
            return False
        lim = self._limiters.get(job_id)
        if lim is not None:
            lim.set_rate(val)
        self._notify_live_speed_hooks(job_id)
        return True

    def refresh(self, job_id: str, new_url: Optional[str] = None) -> bool:
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if new_url:
                pol = effective_origin_policy(job)
                if pol is not None:
                    new_url = validate_policy_url(pol, new_url)
                elif self.redirect_guard is not None and detect_protocol(new_url) in CORE_PROTOCOLS:
                    if not self.redirect_guard(new_url):
                        raise DownloadError(f"blocked url: {new_url}")
                meta_u = dict(job.meta) if isinstance(job.meta, dict) else {}
                meta_u["url_refreshed"] = True
                self.store.update_job_fields(job_id, url=new_url, meta=meta_u)
                job.url = new_url
                job.meta = meta_u
            if job.status in (Status.FAILED, Status.PAUSED, Status.CANCELED):
                # Conditional transition: never clobber a concurrent pause/cancel.
                if job.status == Status.FAILED:
                    meta = dict(job.meta) if isinstance(job.meta, dict) else {}
                    meta["retry_count"] = int(meta.get("retry_count") or 0) + 1
                    self.store.update_job_fields(job_id, meta=meta)
                if self.store.set_job_status(
                    job_id, Status.QUEUED, clear_error=True, clear_finished=True,
                    speed=0.0, clear_worker=True,
                    only_if=(Status.FAILED, Status.PAUSED, Status.CANCELED),
                ):
                    self._wake_event.set()
                    updated = self.store.get_job(job_id) or job
                    self._emit("job.refreshed", updated)
            elif job.status == Status.COMPLETED and job.file_missing:
                # Re-download a completed job whose output file was deleted/moved on disk.
                meta = dict(job.meta) if isinstance(job.meta, dict) else {}
                meta["elapsed_seconds"] = 0.0
                meta["retry_count"] = 0
                self.store.update_job_fields(job_id, downloaded=0, started=None, meta=meta)
                if self.store.set_job_status(
                    job_id, Status.QUEUED, clear_error=True, clear_finished=True,
                    speed=0.0, clear_worker=True,
                    only_if=(Status.COMPLETED,),
                ):
                    self._wake_event.set()
                    updated = self.store.get_job(job_id) or job
                    self._emit("job.refreshed", updated)
            return True

    def wait(self, job_ids: Optional[list] = None, timeout: Optional[float] = None) -> bool:
        """Block until given jobs (or all) finish. PAUSED is treated as terminal.

        Returns False when a requested job id does not exist (nothing to wait for).
        """
        end = None if timeout is None else time.time() + timeout
        ids = set(job_ids) if job_ids else None
        if ids is not None and not ids <= {j.id for j in self.store.list_jobs()}:
            return False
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
        if self._passive:
            self.wait([job.id], timeout=None)
        else:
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
        self._seen_settings_rev = self.store.bump_settings_rev()
        self._wake_event.set()
        return n

    def set_concurrency(self, n: int) -> int:
        return self.set_max_concurrent(n)

    def set_global_speed_limit(self, bytes_per_sec: int, *, persist: bool = True) -> int:
        val = max(0, int(bytes_per_sec))
        self.speed_limit = val
        self._global_limiter.set_rate(val)
        self._notify_live_speed_hooks()
        if persist:
            self.store.set_setting("speed_limit", val)
            self._seen_settings_rev = self.store.bump_settings_rev()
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
            "tui_theme": getattr(self, "tui_theme", "abyssal"),
            "proxy_mode": getattr(self, "proxy_mode", "system"),
            "proxy_url": redact_url(getattr(self, "proxy_url", "")),
            "has_proxy_credentials": url_has_credentials(getattr(self, "proxy_url", "")),
            "duplicate_policy": getattr(self, "duplicate_policy", "smart"),
            "user_agent": getattr(self, "user_agent", ""),
            "max_connections_per_host": getattr(self, "max_connections_per_host", 8),
            "max_total_connections": getattr(self, "max_total_connections", 32),
            "connection_stats": self.connection_governor.stats(),
            "traffic_mode": getattr(self, "traffic_mode", "high"),
            "snail_mode": getattr(self, "traffic_mode", "high") == "snail",
            "snail_speed_limit": getattr(self, "snail_speed_limit", DEFAULT_SNAIL_SPEED_LIMIT),
            "prevent_sleep": getattr(self, "prevent_sleep", "off"),
            "sleep_inhibited": self._sleep_inhibitor.active,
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
        proxy_mode: Optional[str] = None,
        proxy_url: Optional[str] = None,
        duplicate_policy: Optional[str] = None,
        user_agent: Optional[str] = None,
        max_connections_per_host: Optional[int] = None,
        max_total_connections: Optional[int] = None,
        traffic_mode: Optional[str] = None,
        snail_speed_limit: Optional[int] = None,
        prevent_sleep: Optional[str] = None,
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
        if proxy_mode is not None and str(proxy_mode).strip():
            pm = str(proxy_mode).strip().lower()
            if pm == "none":
                pm = "direct"
            if pm not in VALID_PROXY_MODES:
                raise ValueError(f"invalid proxy_mode: {proxy_mode!r}")
            self.proxy_mode = pm
            self.store.set_setting("proxy_mode", self.proxy_mode)
        if proxy_url is not None:
            incoming = str(proxy_url).strip()
            # Avoid clobbering stored proxy credentials when UI echoes back the redacted value.
            if not (incoming and self.proxy_url and incoming == redact_url(self.proxy_url)):
                self.proxy_url = incoming
                self.store.set_setting("proxy_url", self.proxy_url)
        if duplicate_policy is not None and str(duplicate_policy).strip():
            dp = str(duplicate_policy).strip().lower()
            if dp not in VALID_DUPLICATE_POLICIES:
                raise ValueError(f"invalid duplicate_policy: {duplicate_policy!r}")
            self.duplicate_policy = dp
            self.store.set_setting("duplicate_policy", self.duplicate_policy)
        if user_agent is not None:
            self.user_agent = str(user_agent).strip()
            self.store.set_setting("user_agent", self.user_agent)
        if max_connections_per_host is not None:
            self.max_connections_per_host = max(0, int(max_connections_per_host))
            self.store.set_setting("max_connections_per_host", self.max_connections_per_host)
            self.connection_governor.update_limits(max_per_host=self.max_connections_per_host)
        if max_total_connections is not None:
            self.max_total_connections = max(0, int(max_total_connections))
            self.store.set_setting("max_total_connections", self.max_total_connections)
            self.connection_governor.update_limits(max_total=self.max_total_connections)
        if snail_speed_limit is not None:
            self.snail_speed_limit = max(1024, int(snail_speed_limit))
            self.store.set_setting("snail_speed_limit", self.snail_speed_limit)
            if self.traffic_mode == "snail":
                self.set_global_speed_limit(self.snail_speed_limit, persist=True)
        if prevent_sleep is not None and str(prevent_sleep).strip():
            ps = str(prevent_sleep).strip().lower()
            if ps not in VALID_PREVENT_SLEEP_MODES:
                raise ValueError(f"invalid prevent_sleep: {prevent_sleep!r}")
            self.prevent_sleep = ps
            self.store.set_setting("prevent_sleep", self.prevent_sleep)
            self._update_sleep_inhibitor()
        if traffic_mode is not None and str(traffic_mode).strip():
            return self.set_traffic_mode(str(traffic_mode))
        self._seen_settings_rev = self.store.bump_settings_rev()
        return self.get_config()

    def set_traffic_mode(self, mode: str) -> dict:
        """Switch traffic profile (`high`, `medium`, `low`, `snail`), remembering pre-snail settings."""
        m = (mode or "").strip().lower()
        if m not in VALID_TRAFFIC_MODES:
            raise ValueError(f"invalid traffic_mode: {mode!r} (expected one of {', '.join(VALID_TRAFFIC_MODES)})")
        if m == "snail":
            if self.traffic_mode != "snail":
                self._prev_traffic_mode = self.traffic_mode
                self.store.set_setting("prev_traffic_mode", self._prev_traffic_mode)
                self.store.set_setting("_pre_snail_speed_limit", int(self.speed_limit))
                self.store.set_setting("_pre_snail_max_per_host", int(self.max_connections_per_host))
                self.store.set_setting("_pre_snail_max_total", int(self.max_total_connections))
            self.traffic_mode = "snail"
            self.store.set_setting("traffic_mode", "snail")
            self.set_global_speed_limit(self.snail_speed_limit, persist=True)
            self.max_connections_per_host = 1
            self.max_total_connections = 2
            self.store.set_setting("max_connections_per_host", self.max_connections_per_host)
            self.store.set_setting("max_total_connections", self.max_total_connections)
            self.connection_governor.update_limits(
                max_per_host=self.max_connections_per_host,
                max_total=self.max_total_connections,
            )
        else:
            if m == "high":
                new_lim = 0
                new_host = 8
                new_tot = 32
            elif m == "medium":
                new_lim = DEFAULT_MEDIUM_SPEED_LIMIT
                new_host = 4
                new_tot = 16
            else:  # low
                new_lim = DEFAULT_LOW_SPEED_LIMIT
                new_host = 2
                new_tot = 8
            self.traffic_mode = m
            self._prev_traffic_mode = m
            self.store.set_setting("traffic_mode", m)
            self.store.set_setting("prev_traffic_mode", m)
            self.set_global_speed_limit(new_lim, persist=True)
            self.max_connections_per_host = new_host
            self.max_total_connections = new_tot
            self.store.set_setting("max_connections_per_host", self.max_connections_per_host)
            self.store.set_setting("max_total_connections", self.max_total_connections)
            self.connection_governor.update_limits(
                max_per_host=self.max_connections_per_host,
                max_total=self.max_total_connections,
            )
        self._seen_settings_rev = self.store.bump_settings_rev()
        self._emit("config.traffic_mode", data={"traffic_mode": self.traffic_mode, "speed_limit": self.speed_limit})
        return self.get_config()

    def toggle_snail_mode(self, enabled: Optional[bool] = None) -> dict:
        """1-click Snail Mode toggle: entering saves prior state; exiting restores exact prior mode & caps."""
        currently_snail = (self.traffic_mode == "snail")
        want_snail = (not currently_snail) if enabled is None else bool(enabled)
        if want_snail:
            return self.set_traffic_mode("snail")
        if not currently_snail:
            return self.get_config()
        prev_mode = str(self.store.get_setting("prev_traffic_mode", self._prev_traffic_mode) or "high").strip().lower()
        if prev_mode not in VALID_TRAFFIC_MODES or prev_mode == "snail":
            prev_mode = "high"
        saved_lim = self.store.get_setting("_pre_snail_speed_limit", None)
        saved_host = self.store.get_setting("_pre_snail_max_per_host", None)
        saved_tot = self.store.get_setting("_pre_snail_max_total", None)
        self.traffic_mode = prev_mode
        self._prev_traffic_mode = prev_mode
        self.store.set_setting("traffic_mode", prev_mode)
        if saved_lim is not None:
            self.set_global_speed_limit(max(0, int(saved_lim)), persist=True)
        if saved_host is not None:
            self.max_connections_per_host = max(0, int(saved_host))
            self.store.set_setting("max_connections_per_host", self.max_connections_per_host)
        if saved_tot is not None:
            self.max_total_connections = max(0, int(saved_tot))
            self.store.set_setting("max_total_connections", self.max_total_connections)
        self.connection_governor.update_limits(
            max_per_host=self.max_connections_per_host,
            max_total=self.max_total_connections,
        )
        self._seen_settings_rev = self.store.bump_settings_rev()
        self._emit("config.traffic_mode", data={"traffic_mode": self.traffic_mode, "speed_limit": self.speed_limit})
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
        pol = effective_origin_policy(job)
        fields: dict = {}
        if url is not None and url.strip() and url.strip() != job.url:
            clean_u = url.strip()
            if pol is not None:
                clean_u = validate_policy_url(pol, clean_u)
            if self.redirect_guard is not None and detect_protocol(clean_u) in CORE_PROTOCOLS:
                if not self.redirect_guard(clean_u):
                    raise DownloadError(f"blocked url: {clean_u}")
            fields["url"] = clean_u
            meta_u = dict(job.meta) if isinstance(job.meta, dict) else {}
            meta_u["url_refreshed"] = True
            fields["meta"] = meta_u
        if priority is not None:
            fields["priority"] = int(priority)
        if queue is not None and queue.strip():
            fields["queue"] = queue.strip()
        if connections is not None:
            c_val = max(1, int(connections))
            if pol is not None:
                validate_policy_caps(pol, connections=c_val)
            fields["connections"] = c_val
        if speed_limit is not None:
            fields["speed_limit"] = max(0, int(speed_limit))
            lim = self._limiters.get(job_id)
            if lim is not None:
                lim.set_rate(fields["speed_limit"])
            self._notify_live_speed_hooks(job_id)
        if backend is not None and backend.strip():
            b_val = backend.strip()
            if pol is not None:
                b_val = validate_policy_backend(pol, b_val)
            fields["backend"] = b_val
        if category is not None:
            fields["category"] = category.strip() or None
        if fields:
            self.store.update_job_fields(job_id, **fields)
            if "priority" in fields or "queue" in fields:
                self._wake_event.set()
        return True

    def _preempt_if_needed_locked(self, target: Job) -> Optional[str]:
        """If concurrency slots are full with lower-priority active jobs, yield one back to QUEUED."""
        global_full = self._running_unpaused_count() >= self.max_concurrent
        queue_full = self._queue_active_count(target.queue) >= self._queue_concurrency(target.queue)
        if not global_full and not queue_full:
            return None

        candidates: list[Job] = []
        for jid in self._active:
            if jid == target.id:
                continue
            if jid not in self._releases_on_pause:
                continue
            p = self._pause_flags.get(jid)
            s = self._stop_flags.get(jid)
            if (p is not None and p.is_set()) or (s is not None and s.is_set()):
                continue
            aj = self.store.get_job(jid)
            if aj is None or aj.status != Status.ACTIVE:
                continue
            if queue_full and not global_full and aj.queue != target.queue:
                continue
            if aj.priority < target.priority:
                candidates.append(aj)

        if not candidates:
            return None
        victim = min(candidates, key=lambda j: (j.priority, -(j.created or 0.0)))
        if self.store.set_job_status(
            victim.id, Status.QUEUED, speed=0.0, clear_worker=True, only_if=(Status.ACTIVE,)
        ):
            ev = self._pause_flags.get(victim.id)
            if ev is not None:
                ev.set()
            self._wake_event.set()
            self._emit("job.preempted", victim, data={"by": target.id, "priority": target.priority})
            return victim.id
        return None

    def set_priority(self, job_id: str, priority, *, preempt: bool = False) -> bool:
        """Set a job's download priority (Low=-1, Normal=0, High=1, or custom int).

        Queued jobs immediately reorder by `priority DESC, created ASC`.
        When `preempt=True` and the job is queued, a lower-priority active job yields back
        to QUEUED so this job can start right away.
        """
        prio = parse_priority(priority)
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            self.store.update_job_fields(job_id, priority=prio)
            job.priority = prio
            if preempt and job.status == Status.QUEUED:
                self._preempt_if_needed_locked(job)
            self._wake_event.set()
        self._emit("job.priority", job, data={"priority": prio})
        return True

    def prioritize_now(self, job_id: str) -> bool:
        """Set High priority (top of queue), ensure queued, and preempt a lower-priority active job."""
        with self._lock:
            job = self.store.get_job(job_id)
            if not job:
                return False
            if job.status == Status.COMPLETED and not job.file_missing:
                return False
            others = [
                j.priority for j in self.store.list_jobs()
                if j.id != job_id and j.status in (Status.ACTIVE, Status.QUEUED)
            ]
            new_prio = max(PRIORITY_HIGH, job.priority)
            if others and max(others) >= new_prio:
                new_prio = max(others) + 1
            fields: dict = {"priority": new_prio}
            if job.status == Status.COMPLETED and job.file_missing:
                meta = dict(job.meta) if isinstance(job.meta, dict) else {}
                meta["elapsed_seconds"] = 0.0
                meta["retry_count"] = 0
                fields.update({"downloaded": 0, "started": None, "meta": meta})
            self.store.update_job_fields(job_id, **fields)
            if job.status in (Status.PAUSED, Status.FAILED, Status.CANCELED, Status.COMPLETED):
                self.store.set_job_status(
                    job_id, Status.QUEUED, clear_error=True, clear_finished=True,
                    speed=0.0, clear_worker=True,
                    only_if=(Status.PAUSED, Status.FAILED, Status.CANCELED, Status.COMPLETED),
                )
                if job_id not in self._active:
                    ev = self._pause_flags.get(job_id)
                    if ev is not None:
                        ev.clear()
            updated = self.store.get_job(job_id) or job
            if updated.status == Status.QUEUED:
                self._preempt_if_needed_locked(updated)
            self._wake_event.set()
        self._emit("job.priority", updated, data={"priority": updated.priority, "preempt": True})
        return True

    def remove_queue(self, name: str) -> bool:
        ok = self.store.remove_queue(name)
        if ok:
            self._seen_settings_rev = self.store.bump_settings_rev()
        return ok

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
        self._seen_settings_rev = self.store.bump_settings_rev()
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
        self._seen_settings_rev = self.store.bump_settings_rev()
        return self.get_config()["domain_auth"]

    def pause_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.ACTIVE, Status.QUEUED) and self.pause(j.id))

    def resume_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED) and self.resume(j.id))

    def cancel_all(self) -> int:
        return sum(1 for j in self.list() if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED) and self.cancel(j.id))

    def purge_completed(self, remove_files: bool = False, *, path_guard=None) -> int:
        targets = [
            j for j in self.list()
            if j.status in (Status.COMPLETED, Status.CANCELED, Status.FAILED)
        ]
        if remove_files and path_guard is not None:
            for j in targets:
                if j.dest and not path_guard(j.dest):
                    raise ValueError(f"refusing to purge file outside allowed roots: {j.dest}")
        n = 0
        for j in targets:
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
            "missing": sum(1 for j in jobs if j.file_missing),
            "downloading_bytes_per_sec": round(sum(j.speed for j in jobs if j.status == Status.ACTIVE), 2),
            "max_concurrent": self.max_concurrent,
        }
