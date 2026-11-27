"""Simple scheduler for timed downloads (Ario-style)."""
from __future__ import annotations

import datetime
import threading
from typing import Callable

from .model import Schedule


def _now(tzname: str = "UTC") -> datetime.datetime:
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(tzname)
    except Exception:
        tz = datetime.timezone.utc
    return datetime.datetime.now(tz)


def _parse_hm(s: str):
    h, m = s.split(":")
    return int(h), int(m)


def in_window(sched: Schedule, now: datetime.datetime) -> bool:
    """Whether `now` is within start..stop window (if any)."""
    if not sched.start or not sched.stop:
        return True
    try:
        sh, sm = _parse_hm(sched.start)
        eh, em = _parse_hm(sched.stop)
    except Exception:
        return True
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    cur = now.hour * 60 + now.minute
    if start_min <= end_min:
        return start_min <= cur <= end_min
    # overnight window
    return cur >= start_min or cur <= end_min


def should_fire(sched: Schedule, now: datetime.datetime, last_fired: float) -> bool:
    if not sched.enabled:
        return False
    if not in_window(sched, now):
        return False
    if sched.kind == "at":
        if sched.at:
            try:
                target = datetime.datetime.fromisoformat(sched.at)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=now.tzinfo)
                return now >= target and last_fired < target.timestamp()
            except Exception:
                return False
        return False
    if sched.kind == "daily":
        if sched.at:
            try:
                h, m = _parse_hm(sched.at)
            except Exception:
                h, m = 0, 0
        else:
            h, m = 0, 0
        key = now.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
        return now.timestamp() >= key and last_fired < key
    if sched.kind == "weekly":
        days = sched.days or list(range(7))
        if now.weekday() not in days:
            return False
        if sched.at:
            try:
                h, m = _parse_hm(sched.at)
            except Exception:
                h, m = 0, 0
        else:
            h, m = 0, 0
        key = now.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
        return now.timestamp() >= key and last_fired < key
    if sched.kind == "interval":
        return sched.interval_seconds > 0 and (now.timestamp() - last_fired) >= sched.interval_seconds
    return False


class Scheduler(threading.Thread):
    def __init__(self, get_schedules: Callable[[], list], on_fire: Callable[[Schedule], None],
                 tick: float = 5.0):
        super().__init__(daemon=True)
        self.get_schedules = get_schedules
        self.on_fire = on_fire
        self.tick = tick
        self.stop_event = threading.Event()
        self.last_fired: dict = {}

    def stop(self):
        self.stop_event.set()

    def run(self):
        while not self.stop_event.is_set():
            try:
                now = _now()
                for sched in self.get_schedules():
                    last = self.last_fired.get(sched.id, 0.0)
                    if should_fire(sched, now, last):
                        self.last_fired[sched.id] = now.timestamp()
                        try:
                            self.on_fire(sched)
                        except Exception:
                            pass
            except Exception:
                pass
            self.stop_event.wait(self.tick)
