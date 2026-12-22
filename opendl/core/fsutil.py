"""Filesystem helpers shared by core, web and MCP."""
from __future__ import annotations

import errno
import hashlib
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

_PERMANENT_DISK_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "ENOSPC", None),
        getattr(errno, "EROFS", None),
        getattr(errno, "EISDIR", None),
        getattr(errno, "ENAMETOOLONG", None),
        getattr(errno, "EFBIG", None),
        getattr(errno, "EDQUOT", None),
    ) if e is not None
)
# Windows WinError codes that represent permanent disk/path failures (never transient):
# 19=ERROR_WRITE_PROTECT, 21=ERROR_NOT_READY, 39=ERROR_HANDLE_DISK_FULL,
# 112=ERROR_DISK_FULL, 123=ERROR_INVALID_NAME, 206=ERROR_FILENAME_EXCED_RANGE,
# 1006=ERROR_FILE_INVALID
_PERMANENT_WINERRORS = frozenset({19, 21, 39, 112, 123, 206, 1006})
# Transient Windows file-lock WinError codes (Defender / AV / Search Indexer):
# 5=ERROR_ACCESS_DENIED, 32=ERROR_SHARING_VIOLATION, 33=ERROR_LOCK_VIOLATION
_TRANSIENT_LOCK_WINERRORS = frozenset({5, 32, 33})
_DOUBLE_ARCH_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz4", ".user.js")
_TEMP_SUFFIXES = (".part", ".opendl", ".opendl-parts", ".hls-parts")


def is_permanent_disk_error(exc: BaseException) -> bool:
    """Return True when an OSError represents a non-transient disk/path/media failure."""
    if not isinstance(exc, OSError):
        return False
    err_no = getattr(exc, "errno", None)
    if err_no in _PERMANENT_DISK_ERRNOS:
        return True
    win_err = getattr(exc, "winerror", None)
    if win_err in _PERMANENT_WINERRORS:
        return True
    return False


def is_transient_file_lock(exc: BaseException) -> bool:
    """Return True for transient Windows AV / sharing lock errors during rename/delete."""
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError):
        win_err = getattr(exc, "winerror", None)
        if win_err in _TRANSIENT_LOCK_WINERRORS:
            return True
    return False


def fit_path_for_os(
    dest_dir: str,
    filename: str,
    *,
    reserve_suffix: int = 44,
    max_path_len: int = 255,
    force_limit: bool = False,
) -> str:
    """Shorten `filename` (preserving extension + short hash) so full path stays under Windows MAX_PATH.

    `reserve_suffix` leaves room for temporary sidecar names such as `.opendl.tmp.<pid>.<tid>`.
    On POSIX (unless `force_limit=True`), only ensures the basename fits within 255 bytes/chars.
    """
    name = (filename or "download").strip() or "download"
    if os.name != "nt" and not force_limit:
        if len(name) <= 240:
            return name
        max_name = 240
    else:
        abs_dir = os.path.abspath(dest_dir or ".")
        sep_len = 0 if abs_dir.endswith(("\\", "/")) else 1
        budget = max_path_len - len(abs_dir) - sep_len - max(0, int(reserve_suffix))
        if len(name) <= budget:
            return name
        max_name = max(16, budget)

    low = name.lower()
    ext = ""
    for d_ext in _DOUBLE_ARCH_EXTS:
        if low.endswith(d_ext) and len(name) > len(d_ext):
            ext = name[-len(d_ext):]
            stem = name[:-len(d_ext)]
            break
    else:
        stem, ext = os.path.splitext(name)
        if len(ext) > 24:
            stem, ext = name, ""

    tag = "_" + hashlib.sha1(name.encode("utf-8", errors="replace")).hexdigest()[:6]
    keep_stem = max_name - len(ext) - len(tag)
    if keep_stem < 4:
        # Directory itself is extremely deep: keep short hash + capped ext
        ext_cut = ext[: max(0, max_name - len(tag) - 4)]
        stem_cut = (stem[:4] or "file").rstrip(" .") or "file"
        return f"{stem_cut}{tag}{ext_cut}"
    trimmed = stem[:keep_stem].rstrip(" ._-") or stem[:keep_stem].rstrip(" .") or "file"
    return f"{trimmed}{tag}{ext}"


def _windows_principal() -> str:
    user = (os.environ.get("USERNAME") or "").strip()
    if not user:
        return ""
    domain = (os.environ.get("USERDOMAIN") or "").strip()
    return f"{domain}\\{user}" if domain else user


def secure_file_permissions(path: str) -> None:
    """Best-effort owner-only permissions for secret files (tokens, keys, DB).

    POSIX: chmod 0600. Windows: restrict ACL to the current user with icacls.
    """
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    principal = _windows_principal()
    if not principal:
        return
    try:
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{principal}:F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:
        pass


def secure_dir_permissions(path: str) -> None:
    """Best-effort owner-only permissions for state directories (0700 / owner ACL)."""
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    if os.name != "nt":
        return
    principal = _windows_principal()
    if not principal:
        return
    try:
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{principal}:(OI)(CI)F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:
        pass


def replace_with_retry(
    src: str,
    dst: str,
    *,
    retries: int = 18,
    delay: float = 0.05,
    max_wait: float = 15.0,
    on_retry: Optional[Callable[[int, OSError], None]] = None,
) -> None:
    """Atomic os.replace with bounded backoff for transient Windows AV / Defender file locks.

    Handles both `PermissionError` and Windows sharing/lock violations (`WinError 5/32/33`)
    so completed downloads are not failed while an antivirus scanner briefly inspects `.part`.
    """
    attempts = max(1, int(retries))
    deadline = time.monotonic() + max(0.0, float(max_wait))
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            is_lock = is_transient_file_lock(exc)
            now = time.monotonic()
            if os.name != "nt" or not is_lock or attempt + 1 >= attempts or now >= deadline:
                raise
            if on_retry is not None:
                try:
                    on_retry(attempt + 1, exc)
                except Exception:
                    pass
            wait_s = min(1.5, float(delay) * (1.45 ** attempt))
            rem = deadline - now
            if rem <= 0:
                raise
            time.sleep(min(wait_s, rem))


def write_secret_file(path: str, content: str | bytes) -> None:
    """Atomically write secret content with owner-only permissions from creation."""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    tmp_path = os.path.join(parent, f".{os.path.basename(abs_path)}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp_path, flags, 0o600)
    try:
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        secure_file_permissions(tmp_path)
        replace_with_retry(tmp_path, abs_path)
        secure_file_permissions(abs_path)
    except Exception:
        remove_file_quiet(tmp_path)
        raise


def write_secret_temp_file(
    content: str | bytes,
    *,
    prefix: str = "opendl-sec-",
    suffix: str = ".conf",
    directory: Optional[str] = None,
) -> str:
    """Create an owner-only temporary file containing secret config/headers."""
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    target_dir = directory or tempfile.gettempdir()
    os.makedirs(target_dir, mode=0o700, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=target_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
        secure_file_permissions(path)
        return path
    except Exception:
        remove_file_quiet(path)
        raise


def remove_file_quiet(path: Optional[str]) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def quarantine_file(src_path: str, dest_path: str, *, actual_hash: str = "") -> str:
    """Move a checksum-mismatched download to a sibling quarantine path instead of deleting it.

    Keeps the file in the same directory as `dest_path` so the rename stays atomic on
    the same volume and remains inside any configured allowed roots (e.g. MCP sandbox).
    """
    src_abs = os.path.abspath(src_path)
    dest_abs = os.path.abspath(dest_path)
    parent = os.path.dirname(dest_abs) or "."
    os.makedirs(parent, exist_ok=True)
    base = os.path.basename(dest_abs) or "download"
    tag = (actual_hash or "mismatch")[:12]
    suffix = f".quarantine.{tag}"
    max_base = max(1, 240 - len(suffix) - 8)
    safe_base = base[:max_base].rstrip(" .") or "download"
    candidate = os.path.join(parent, f"{safe_base}{suffix}")
    counter = 1
    while os.path.exists(candidate):
        candidate = os.path.join(parent, f"{safe_base}{suffix}-{counter}")
        counter += 1
    replace_with_retry(src_abs, candidate)
    return candidate


class AsyncFileWriter:
    """Decoupled background file writer with bounded backpressure, sequential write
    coalescing, and 50ms-latency-adaptive chunked background preallocation.

    A single dedicated thread owns all seeks/writes to the file handle so
    multi-connection network workers never contend on disk I/O locks and real
    incoming writes always take priority over background preallocation.
    """

    DEFAULT_MAX_QUEUED_BYTES = 8 * 1024 * 1024
    DEFAULT_MAX_COALESCE_BYTES = 2 * 1024 * 1024
    INITIAL_PREALLOC_CHUNK = 128 * 1024
    MAX_PREALLOC_CHUNK = 8 * 1024 * 1024
    ADAPTIVE_THRESHOLD_SEC = 0.051

    def __init__(
        self,
        path: str,
        *,
        target_size: int = 0,
        preallocate: bool = True,
        max_queued_bytes: int = DEFAULT_MAX_QUEUED_BYTES,
        max_coalesce_bytes: int = DEFAULT_MAX_COALESCE_BYTES,
        truncate: bool = False,
    ) -> None:
        self.path = os.path.abspath(path)
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._target_size = max(0, int(target_size or 0))
        self._preallocate = bool(preallocate and self._target_size > 0)
        self._max_queued_bytes = max(1024, int(max_queued_bytes))
        self._max_coalesce_bytes = max(4096, int(max_coalesce_bytes))

        mode = "w+b" if (truncate or not os.path.exists(self.path)) else "r+b"
        self._fh = open(self.path, mode)
        try:
            self._fh.seek(0, os.SEEK_END)
            current_size = self._fh.tell()
            if self._preallocate and self._target_size > current_size and self._target_size <= self.INITIAL_PREALLOC_CHUNK:
                # Tiny targets fit in one initial chunk: extend immediately so metadata & tests observe full size.
                self._fh.seek(current_size)
                self._fh.write(b"\x00" * (self._target_size - current_size))
                self._fh.flush()
                current_size = self._target_size
            elif self._preallocate and self._target_size >= 16 * 1024 * 1024 and self._target_size > current_size:
                # Large files on Linux/POSIX: try instant kernel posix_fallocate first to avoid slow HDD zero-fill stalls.
                falloc = getattr(os, "posix_fallocate", None)
                if callable(falloc):
                    try:
                        falloc(self._fh.fileno(), current_size, self._target_size - current_size)
                        current_size = self._target_size
                    except OSError as exc:
                        if is_permanent_disk_error(exc):
                            raise
        except Exception:
            try:
                self._fh.close()
            except OSError:
                pass
            raise

        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._queue: deque[tuple[int, bytes]] = deque()
        self._queued_bytes = 0
        self._pending_seq = 0
        self._flushed_seq = 0
        self._allocated = current_size
        self._prealloc_chunk = self.INITIAL_PREALLOC_CHUNK
        self._max_prealloc_chunk_seen = self.INITIAL_PREALLOC_CHUNK if current_size >= self._target_size else 0
        self._error: Optional[Exception] = None
        self._closing = False
        self._closed = False
        self._thread = threading.Thread(
            target=self._run,
            name="opendl-async-writer",
            daemon=True,
        )
        self._thread.start()

    @property
    def allocated_bytes(self) -> int:
        with self._lock:
            return self._allocated

    @property
    def prealloc_complete(self) -> bool:
        with self._lock:
            return (not self._preallocate) or self._allocated >= self._target_size

    @property
    def max_prealloc_chunk_seen(self) -> int:
        with self._lock:
            return self._max_prealloc_chunk_seen

    @property
    def error(self) -> Optional[Exception]:
        with self._lock:
            return self._error

    def _write_raw(self, offset: int, payload: bytes) -> None:
        self._fh.seek(offset)
        self._fh.write(payload)

    def write(self, offset: int, data: bytes, *, stop_event=None) -> None:
        if not data:
            return
        payload = bytes(data)
        size = len(payload)
        with self._cv:
            while True:
                if self._error is not None:
                    raise self._error
                if self._closing or self._closed:
                    raise ValueError("AsyncFileWriter is closed")
                if stop_event is not None and stop_event.is_set():
                    raise InterruptedError("write canceled")
                # Allow enqueuing if queue is empty (even if single chunk > max_queued_bytes)
                # or if total queued bytes stays within backpressure budget.
                if self._queued_bytes == 0 or (self._queued_bytes + size) <= self._max_queued_bytes:
                    self._queue.append((offset, payload))
                    self._queued_bytes += size
                    self._pending_seq += 1
                    self._cv.notify_all()
                    return
                self._cv.wait(timeout=0.05)

    def flush(self, timeout: Optional[float] = None) -> None:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cv:
            target_seq = self._pending_seq
            while self._flushed_seq < target_seq and self._error is None and not self._closed:
                rem = None if deadline is None else max(0.0, deadline - time.monotonic())
                if rem is not None and rem <= 0:
                    raise TimeoutError("AsyncFileWriter.flush timed out")
                self._cv.wait(timeout=0.05 if rem is None else min(0.05, rem))
            if self._error is not None:
                raise self._error

    def wait_prealloc(self, timeout: Optional[float] = None) -> bool:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cv:
            while self._preallocate and self._allocated < self._target_size and self._error is None and not self._closed:
                rem = None if deadline is None else max(0.0, deadline - time.monotonic())
                if rem is not None and rem <= 0:
                    return False
                self._cv.wait(timeout=0.05 if rem is None else min(0.05, rem))
            if self._error is not None:
                raise self._error
            return self._allocated >= self._target_size

    def _run(self) -> None:
        try:
            while True:
                batch_offset: Optional[int] = None
                chunks: list[bytes] = []
                batch_bytes = 0
                batch_count = 0
                do_prealloc_from: Optional[int] = None
                do_prealloc_len = 0

                with self._cv:
                    while (
                        not self._queue
                        and not self._closing
                        and self._error is None
                        and not (self._preallocate and self._allocated < self._target_size)
                    ):
                        self._cv.wait(timeout=0.1)

                    if self._error is not None:
                        break

                    if self._queue:
                        off0, data0 = self._queue.popleft()
                        batch_offset = off0
                        chunks.append(data0)
                        batch_bytes = len(data0)
                        batch_count = 1
                        next_off = off0 + batch_bytes
                        # Coalesce contiguous sequential chunks without reordering non-contiguous writes
                        while self._queue and batch_bytes < self._max_coalesce_bytes:
                            peek_off, peek_data = self._queue[0]
                            if peek_off != next_off or (batch_bytes + len(peek_data)) > self._max_coalesce_bytes:
                                break
                            self._queue.popleft()
                            chunks.append(peek_data)
                            batch_bytes += len(peek_data)
                            batch_count += 1
                            next_off += len(peek_data)
                    elif self._closing:
                        break
                    elif self._preallocate and self._allocated < self._target_size:
                        do_prealloc_from = self._allocated
                        do_prealloc_len = min(self._prealloc_chunk, self._target_size - self._allocated)

                if batch_offset is not None:
                    payload = chunks[0] if len(chunks) == 1 else b"".join(chunks)
                    try:
                        self._write_raw(batch_offset, payload)
                        if not self._queue:
                            self._fh.flush()
                    except Exception as exc:
                        with self._cv:
                            self._queued_bytes = max(0, self._queued_bytes - batch_bytes)
                            self._error = exc
                            self._cv.notify_all()
                        break
                    end_pos = batch_offset + len(payload)
                    with self._cv:
                        self._queued_bytes = max(0, self._queued_bytes - batch_bytes)
                        if end_pos > self._allocated:
                            self._allocated = end_pos
                        self._flushed_seq += batch_count
                        self._cv.notify_all()
                elif do_prealloc_from is not None and do_prealloc_len > 0:
                    t0 = time.monotonic()
                    try:
                        # Only ever append at current EOF (_allocated) so preallocation never clobbers real data.
                        self._write_raw(do_prealloc_from, b"\x00" * do_prealloc_len)
                        self._fh.flush()
                    except Exception as exc:
                        with self._cv:
                            self._error = exc
                            self._cv.notify_all()
                        break
                    dt = time.monotonic() - t0
                    with self._cv:
                        end_pos = do_prealloc_from + do_prealloc_len
                        if end_pos > self._allocated:
                            self._allocated = end_pos
                        if do_prealloc_len > self._max_prealloc_chunk_seen:
                            self._max_prealloc_chunk_seen = do_prealloc_len
                        if dt < self.ADAPTIVE_THRESHOLD_SEC:
                            self._prealloc_chunk = min(self.MAX_PREALLOC_CHUNK, self._prealloc_chunk * 2)
                        else:
                            self._prealloc_chunk = max(self.INITIAL_PREALLOC_CHUNK, self._prealloc_chunk // 2)
                        self._cv.notify_all()
                    if dt >= self.ADAPTIVE_THRESHOLD_SEC:
                        time.sleep(0.005)
        finally:
            try:
                self._fh.flush()
            except OSError:
                pass
            try:
                self._fh.close()
            except OSError:
                pass
            with self._cv:
                self._closed = True
                self._cv.notify_all()

    def close(self, *, raise_on_error: bool = False) -> None:
        with self._cv:
            self._closing = True
            self._cv.notify_all()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=10.0)
        if raise_on_error and self._error is not None:
            raise self._error

    def __enter__(self) -> "AsyncFileWriter":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close(raise_on_error=(exc_type is None))


def check_disk_space_and_writable(
    dest_dir: str,
    *,
    required_bytes: int = 0,
) -> tuple[bool, Optional[str]]:
    """Verify destination directory is writable and has at least `required_bytes` free.

    Returns `(True, None)` on success or `(False, reason)` on failure.
    """
    target = os.path.abspath(os.path.expanduser(dest_dir or "."))
    check_path = target
    while check_path and not os.path.exists(check_path):
        parent = os.path.dirname(check_path)
        if parent == check_path:
            break
        check_path = parent
    if not check_path or not os.path.exists(check_path):
        return False, f"destination path does not exist and cannot be created: {target}"
    if os.path.exists(target) and not os.path.isdir(target):
        return False, f"destination is not a directory: {target}"
    if not os.access(check_path, os.W_OK):
        return False, f"destination directory is not writable: {check_path}"
    need = max(0, int(required_bytes or 0))
    if need > 0:
        try:
            usage = shutil.disk_usage(check_path)
            if usage.free < need:
                return (
                    False,
                    f"insufficient disk space in {check_path}: need {need} bytes, only {usage.free} bytes free",
                )
        except OSError:
            pass
    return True, None


def find_orphaned_temp_files(
    root_dir: str,
    active_dests: set[str],
    *,
    max_depth: int = 2,
) -> list[dict[str, Any]]:
    """Find `.part`, `.opendl`, `.opendl-parts`, and `.hls-parts` items not owned by any known job."""
    base_root = os.path.abspath(os.path.expanduser(root_dir or "."))
    if not os.path.isdir(base_root):
        return []
    norm_owned = {os.path.normcase(os.path.abspath(p)) for p in active_dests if p}
    orphans: list[dict[str, Any]] = []

    def _entry_size(path: str) -> int:
        if os.path.isfile(path):
            try:
                return os.path.getsize(path)
            except OSError:
                return 0
        total = 0
        for dirpath, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(dirpath, fn))
                except OSError:
                    pass
        return total

    def _scan(cur_dir: str, depth: int) -> None:
        try:
            entries = list(os.scandir(cur_dir))
        except OSError:
            return
        for entry in entries:
            name = entry.name
            matched_suffix = ""
            for suf in _TEMP_SUFFIXES:
                if name.endswith(suf) and len(name) > len(suf):
                    matched_suffix = suf
                    break
            if matched_suffix:
                full = os.path.abspath(entry.path)
                base_dest = full[:-len(matched_suffix)]
                if os.path.normcase(base_dest) not in norm_owned:
                    try:
                        st = entry.stat(follow_symlinks=False)
                        mtime = float(st.st_mtime)
                    except OSError:
                        mtime = 0.0
                    orphans.append({
                        "path": full,
                        "base_dest": base_dest,
                        "kind": matched_suffix.lstrip("."),
                        "size": _entry_size(full),
                        "mtime": mtime,
                    })
                continue
            if depth < max_depth and entry.is_dir(follow_symlinks=False) and not name.startswith("."):
                _scan(entry.path, depth + 1)

    _scan(base_root, 0)
    orphans.sort(key=lambda item: (-int(item.get("size") or 0), str(item.get("path") or "")))
    return orphans



