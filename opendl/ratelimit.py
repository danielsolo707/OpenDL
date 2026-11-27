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

    def acquire(self, n: int) -> None:
        if self.rate <= 0 or n <= 0:
            return
        # If n exceeds capacity, process in slices so we never wait for an impossible amount.
        while n > 0:
            take = min(n, int(self.capacity) or 1)
            self._acquire_once(take)
            n -= take

    def _acquire_once(self, n: int) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                elapsed = now - self.last
                self.last = now
                self.allowance = min(self.capacity, self.allowance + elapsed * self.rate)
                if self.allowance >= n:
                    self.allowance -= n
                    return
                need = n - self.allowance
                wait = need / self.rate
                # keep accumulated tokens; do NOT reset; next loop adds elapsed*rate
            time.sleep(min(max(wait, 0.0), 0.5))
