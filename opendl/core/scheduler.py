"""Simple scheduler for timed downloads (Ario-style)."""
from __future__ import annotations

import datetime
import logging
import threading
from typing import Callable, Optional

from .model import Schedule
from .net import in_time_window, parse_hm

_TZ_WARNED: set = set()
_log = logging.getLogger("opendl.scheduler")


def _now(tzname: str = "UTC") -> datetime.datetime:
    if not tzname or tzname.lower() in ("local", "system"):
        return datetime.datetime.now().astimezone()
    tz: datetime.tzinfo
    try:
        import zoneinfo
        tz = zoneinfo.ZoneInfo(tzname)
    except Exception:
        # Windows ships no IANA tz database: without the `tzdata` package the
        # schedule would silently run in UTC. Warn once instead of hiding it.
        if tzname not in _TZ_WARNED:
            _TZ_WARNED.add(tzname)
            _log.warning("timezone %r unavailable (install 'tzdata' on Windows); using UTC", tzname)
        tz = datetime.timezone.utc
    return datetime.datetime.now(tz)


def in_window(sched: Schedule, now: datetime.datetime) -> bool:
    """Whether `now` is within start..stop window (if any)."""
    return in_time_window(sched.start, sched.stop, now)


def should_fire(sched: Schedule, now: datetime.datetime, last_fired: float) -> bool:
    if not sched.enabled:
        return False
    if not in_window(sched, now):
        return False
    if sched.kind == "at":
        if not sched.at:
            return False
        try:
            target = datetime.datetime.fromisoformat(sched.at)
            if target.tzinfo is None:
                target = target.replace(tzinfo=now.tzinfo)
            return now >= target and last_fired < target.timestamp()
        except ValueError:
            pass
        try:
            h, m = parse_hm(sched.at)
        except Exception:
            return False
        target = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now < target:
            return False
        if now - target > datetime.timedelta(hours=12):
            return False
        return last_fired <= 0
    if sched.kind == "daily":
        if sched.at:
            try:
                h, m = parse_hm(sched.at)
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
                h, m = parse_hm(sched.at)
            except Exception:
                h, m = 0, 0
        else:
            h, m = 0, 0
        key = now.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
        return now.timestamp() >= key and last_fired < key
    if sched.kind == "interval":
        return sched.interval_seconds > 0 and (now.timestamp() - last_fired) >= sched.interval_seconds
    return False


def next_fire(sched: Schedule, now: datetime.datetime) -> Optional[datetime.datetime]:
    """Best-effort next fire time after `now` (None when disabled or never)."""
    if not sched.enabled:
        return None
    if sched.kind == "interval":
        if sched.interval_seconds <= 0:
            return None
        iv = float(sched.interval_seconds)
        now_ts = now.timestamp()
        base = float(sched.last_fired) if sched.last_fired else now_ts
        if base > now_ts:
            ts = base + iv
        else:
            steps = int((now_ts - base) // iv) + 1
            ts = base + steps * iv
        return datetime.datetime.fromtimestamp(ts, now.tzinfo)
    if sched.kind == "at":
        if not sched.at:
            return None
        try:
            target = datetime.datetime.fromisoformat(sched.at)
            if target.tzinfo is None:
                target = target.replace(tzinfo=now.tzinfo)
            if sched.last_fired and sched.last_fired >= target.timestamp():
                return None
            return target if target > now else None
        except ValueError:
            pass
        if sched.last_fired and sched.last_fired > 0:
            return None
        try:
            h, m = parse_hm(sched.at)
        except Exception:
            return None
        cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return cand if cand > now else cand + datetime.timedelta(days=1)
    if sched.kind in ("daily", "weekly"):
        h, m = 0, 0
        if sched.at:
            try:
                h, m = parse_hm(sched.at)
            except Exception:
                pass
        days = sched.days or list(range(7))
        for off in range(0, 8):
            cand = (now + datetime.timedelta(days=off)).replace(hour=h, minute=m, second=0, microsecond=0)
            if cand <= now:
                continue
            if sched.kind == "weekly" and cand.weekday() not in days:
                continue
            return cand
    return None


def next_fire_for(sched: Schedule, tzname: Optional[str] = None) -> Optional[datetime.datetime]:
    """`next_fire` evaluated in the schedule's own timezone."""
    return next_fire(sched, _now(tzname or sched.tz or "UTC"))


class Scheduler(threading.Thread):
    def __init__(self, get_schedules: Callable[[], list], on_fire: Callable[[Schedule], None],
                 tick: float = 5.0, get_last_fired: Optional[Callable[[str], float]] = None,
                 set_last_fired: Optional[Callable[[str, float], None]] = None):
        super().__init__(daemon=True)
        self.get_schedules = get_schedules
        self.on_fire = on_fire
        self.tick = tick
        self.stop_event = threading.Event()
        self.last_fired: dict = {}
        self.get_last_fired = get_last_fired
        self.set_last_fired = set_last_fired

    def stop(self):
        self.stop_event.set()

    def run(self):
        while not self.stop_event.is_set():
            try:
                for sched in self.get_schedules():
                    now = _now(sched.tz or "UTC")
                    if self.get_last_fired is not None:
                        last = self.get_last_fired(sched.id)
                        self.last_fired[sched.id] = last
                    else:
                        last = self.last_fired.get(sched.id, sched.last_fired or 0.0)
                    if should_fire(sched, now, last):
                        self.last_fired[sched.id] = now.timestamp()
                        if self.set_last_fired is not None:
                            try:
                                self.set_last_fired(sched.id, now.timestamp())
                            except Exception:
                                pass
                        try:
                            self.on_fire(sched)
                        except Exception:
                            _log.debug("schedule %s on_fire failed", sched.id, exc_info=True)
            except Exception:
                _log.debug("scheduler tick failed", exc_info=True)
            self.stop_event.wait(self.tick)
