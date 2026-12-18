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
