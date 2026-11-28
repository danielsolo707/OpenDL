"""Thread-safe token-bucket rate limiter (bytes/sec)."""
from __future__ import annotations

import threading
import time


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
            with self.lock:
                cap = int(self.capacity) or 1
                rate = self.rate
            if rate <= 0:
                return True
            take = min(n, cap)
            if not self._acquire_once(take, stop_event=stop_event, pause_event=pause_event):
                return False
            n -= take
        return True

    def _acquire_once(self, n: int, *, stop_event=None, pause_event=None) -> bool:
        while True:
            if stop_event is not None and stop_event.is_set():
                return False
            if pause_event is not None and pause_event.is_set():
                time.sleep(0.05)
                continue
            with self.lock:
                if self.rate <= 0:
                    return True
                now = time.monotonic()
                elapsed = now - self.last
                self.last = now
                self.allowance = min(self.capacity, self.allowance + elapsed * self.rate)
                if self.allowance >= n:
                    self.allowance -= n
                    return True
                need = n - self.allowance
                wait = need / self.rate
            time.sleep(min(max(wait, 0.0), 0.1))
