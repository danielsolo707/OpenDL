"""Thread-safe token-bucket rate limiter (bytes/sec) and global connection governor."""
from __future__ import annotations

import threading
import time
from typing import Optional


class RateLimiter:
    def __init__(self, rate: int = 0, capacity: int | None = None):
        self.rate = max(0, int(rate))
        self.capacity = float(capacity if capacity is not None else self.rate)
        self.allowance = self.capacity
        self.last = time.monotonic()
        self.lock = threading.Lock()

    def set_rate(self, rate: int) -> None:
        with self.lock:
            self.rate = max(0, int(rate))
            self.capacity = float(self.rate)
            self.allowance = min(self.allowance, self.capacity)

    def acquire(self, n: int, *, stop_event=None, pause_event=None) -> bool:
        """Consume `n` bytes from the bucket. Returns False if canceled."""
        if stop_event is not None and stop_event.is_set():
            return False
        if self.rate <= 0 or n <= 0:
            return True
        while n > 0:
            if stop_event is not None and stop_event.is_set():
                return False
            consumed = self._acquire_chunk(n, stop_event=stop_event, pause_event=pause_event)
            if consumed is None:
                return False
            if consumed <= 0:
                return True
            n -= consumed
        return True

    def _acquire_chunk(self, remaining: int, *, stop_event=None, pause_event=None) -> int | None:
        """Consume up to `min(remaining, capacity)` bytes, adapting safely if rate drops live."""
        while True:
            if stop_event is not None and stop_event.is_set():
                return None
            if pause_event is not None and pause_event.is_set():
                time.sleep(0.05)
                continue
            with self.lock:
                if self.rate <= 0:
                    return 0
                now = time.monotonic()
                elapsed = now - self.last
                self.last = now
                self.allowance = min(self.capacity, self.allowance + elapsed * self.rate)
                cap = max(1, int(self.capacity))
                take = min(remaining, cap)
                if self.allowance >= take:
                    self.allowance -= take
                    return take
                need = take - self.allowance
                wait = need / self.rate
            time.sleep(min(max(wait, 0.0), 0.1))


class ConnectionLease:
    """RAII lease representing one active outbound connection slot."""

    def __init__(self, governor: "ConnectionGovernor", host_key: tuple[str, int], job_id: Optional[str]) -> None:
        self._governor = governor
        self.host_key = host_key
        self.job_id = job_id
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._governor._release(self.host_key, self.job_id)

    def __enter__(self) -> "ConnectionLease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class ConnectionGovernor:
    """4-tier global connection governor shared across all active jobs.

    Enforces:
      1. `max_per_job` (optional per-job cap),
      2. `max_per_host` per normalized `(host, port)` across ALL active jobs,
      3. `max_total` active outbound connections globally,
      4. `hard_cap` absolute safety ceiling.
    """

    def __init__(
        self,
        *,
        max_per_host: int = 8,
        max_total: int = 32,
        hard_cap: int = 64,
    ) -> None:
        self._lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self.hard_cap = max(1, int(hard_cap))
        self.max_per_host = max(0, int(max_per_host))
        self.max_total = max(0, int(max_total))
        self._active_total = 0
        self._peak_total = 0
        self._per_host: dict[tuple[str, int], int] = {}
        self._per_job: dict[str, int] = {}

    @staticmethod
    def _norm_host(host: str, port: int) -> tuple[str, int]:
        return ((host or "").strip().lower(), int(port or 0))

    def update_limits(
        self,
        *,
        max_per_host: Optional[int] = None,
        max_total: Optional[int] = None,
        hard_cap: Optional[int] = None,
    ) -> None:
        with self._cv:
            if hard_cap is not None:
                self.hard_cap = max(1, int(hard_cap))
            if max_per_host is not None:
                self.max_per_host = max(0, int(max_per_host))
            if max_total is not None:
                self.max_total = max(0, int(max_total))
            self._cv.notify_all()

    def _can_grant_locked(self, host_key: tuple[str, int], job_id: Optional[str], max_per_job: int) -> bool:
        if self._active_total >= self.hard_cap:
            return False
        if self.max_total > 0 and self._active_total >= self.max_total:
            return False
        if self.max_per_host > 0 and self._per_host.get(host_key, 0) >= self.max_per_host:
            return False
        if job_id and max_per_job > 0 and self._per_job.get(job_id, 0) >= max_per_job:
            return False
        return True

    def _grant_locked(self, host_key: tuple[str, int], job_id: Optional[str]) -> ConnectionLease:
        self._active_total += 1
        if self._active_total > self._peak_total:
            self._peak_total = self._active_total
        self._per_host[host_key] = self._per_host.get(host_key, 0) + 1
        if job_id:
            self._per_job[job_id] = self._per_job.get(job_id, 0) + 1
        return ConnectionLease(self, host_key, job_id)

    def try_acquire(
        self,
        host: str,
        port: int,
        *,
        job_id: Optional[str] = None,
        max_per_job: int = 0,
    ) -> Optional[ConnectionLease]:
        host_key = self._norm_host(host, port)
        with self._cv:
            if not self._can_grant_locked(host_key, job_id, max_per_job):
                return None
            return self._grant_locked(host_key, job_id)

    def acquire(
        self,
        host: str,
        port: int,
        *,
        job_id: Optional[str] = None,
        max_per_job: int = 0,
        timeout: Optional[float] = None,
        stop_event=None,
        pause_event=None,
        release_on_pause: bool = False,
    ) -> Optional[ConnectionLease]:
        host_key = self._norm_host(host, port)
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cv:
            while True:
                if stop_event is not None and stop_event.is_set():
                    return None
                if release_on_pause and pause_event is not None and pause_event.is_set():
                    return None
                if self._can_grant_locked(host_key, job_id, max_per_job):
                    return self._grant_locked(host_key, job_id)
                if deadline is not None:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        return None
                    self._cv.wait(timeout=min(0.05, rem))
                else:
                    self._cv.wait(timeout=0.05)

    def _release(self, host_key: tuple[str, int], job_id: Optional[str]) -> None:
        with self._cv:
            self._active_total = max(0, self._active_total - 1)
            cur_h = self._per_host.get(host_key, 0)
            if cur_h <= 1:
                self._per_host.pop(host_key, None)
            else:
                self._per_host[host_key] = cur_h - 1
            if job_id:
                cur_j = self._per_job.get(job_id, 0)
                if cur_j <= 1:
                    self._per_job.pop(job_id, None)
                else:
                    self._per_job[job_id] = cur_j - 1
            self._cv.notify_all()

    def stats(self) -> dict:
        with self._lock:
            return {
                "active_total": self._active_total,
                "peak_total": self._peak_total,
                "active_per_host": {f"{h}:{p}": c for (h, p), c in self._per_host.items()},
                "max_per_host": self.max_per_host,
                "max_total": self.max_total,
                "hard_cap": self.hard_cap,
            }

