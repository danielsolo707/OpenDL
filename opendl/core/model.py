"""Data model for OpenDL."""
from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Optional


class Status(str, Enum):
    QUEUED = "queued"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"


PRIORITY_LOW = -1
PRIORITY_NORMAL = 0
PRIORITY_HIGH = 1
PRIORITY_LEVELS = (PRIORITY_LOW, PRIORITY_NORMAL, PRIORITY_HIGH)

_PRIORITY_NAMES = {
    "low": PRIORITY_LOW,
    "normal": PRIORITY_NORMAL,
    "default": PRIORITY_NORMAL,
    "high": PRIORITY_HIGH,
}


def parse_priority(val) -> int:
    """Parse an integer or priority name ('low', 'normal', 'high')."""
    if isinstance(val, bool):
        return PRIORITY_HIGH if val else PRIORITY_NORMAL
    if isinstance(val, int):
        return val
    s = str(val or "").strip().lower()
    if not s:
        return PRIORITY_NORMAL
    if s in _PRIORITY_NAMES:
        return _PRIORITY_NAMES[s]
    try:
        return int(s)
    except ValueError:
        return PRIORITY_NORMAL


def priority_label(p: int) -> str:
    """Human-readable label for a numeric job priority (Low / Normal / High)."""
    try:
        v = int(p or 0)
    except (TypeError, ValueError):
        v = 0
    if v < 0:
        return "Low"
    if v > 0:
        return "High"
    return "Normal"


def step_priority(current: int, delta: int) -> int:
    """Move a job's priority one level up (+1) or down (-1): Low <-> Normal <-> High."""
    v = int(current or 0)
    if delta > 0:
        return PRIORITY_NORMAL if v < 0 else PRIORITY_HIGH
    if delta < 0:
        return PRIORITY_NORMAL if v > 0 else PRIORITY_LOW
    return v


def cycle_priority(current: int) -> int:
    """Cycle priority: Normal -> High -> Low -> Normal."""
    v = int(current or 0)
    if v == PRIORITY_NORMAL:
        return PRIORITY_HIGH
    if v > 0:
        return PRIORITY_LOW
    return PRIORITY_NORMAL


def new_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class Checksum:
    type: str = "sha256"
    value: Optional[str] = None


@dataclass
class Job:
    url: str
    id: str = field(default_factory=new_id)
    filename: Optional[str] = None
    dest: Optional[str] = None
    status: Status = Status.QUEUED
    priority: int = 0
    queue: str = "default"
    protocol: str = "http"
    backend: str = "auto"
    total: int = 0
    downloaded: int = 0
    speed: float = 0.0
    connections: int = 4
    speed_limit: int = 0  # bytes/sec, 0 = unlimited
    retries: int = 3
    checksum_type: str = "sha256"
    checksum: Optional[str] = None
    category: Optional[str] = None
    schedule_id: Optional[str] = None
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    finished: Optional[float] = None
    error: Optional[str] = None
    meta: dict = field(default_factory=dict)
    worker: Optional[str] = None
    heartbeat: float = 0.0
    origin_policy: Optional[dict] = None

    @property
    def progress(self) -> float:
        if self.total <= 0:
            return 100.0 if self.status == Status.COMPLETED else 0.0
        return round(min(100.0, self.downloaded * 100.0 / self.total), 2)

    @property
    def file_missing(self) -> bool:
        """True when a completed job's output file no longer exists on disk."""
        return bool(self.status == Status.COMPLETED and self.dest and not os.path.exists(self.dest))

    @property
    def duration(self) -> Optional[float]:
        """Active download duration in seconds (accumulated across pauses, or finished - started)."""
        if isinstance(self.meta, dict):
            elapsed = self.meta.get("elapsed_seconds")
            if isinstance(elapsed, (int, float)) and elapsed > 0:
                return float(elapsed)
        if self.started is not None and self.finished is not None and self.finished >= self.started:
            return float(self.finished - self.started)
        return None

    @property
    def avg_speed(self) -> Optional[float]:
        """Average transfer speed in bytes/sec for completed or active transfers."""
        dur = self.duration
        size = self.downloaded if (self.downloaded > 0 or self.status != Status.COMPLETED) else self.total
        if dur is None or dur <= 0 or size <= 0:
            return None
        return float(size) / dur

    @property
    def retry_count(self) -> int:
        """Actual number of retry attempts recorded for this job."""
        if isinstance(self.meta, dict):
            val = self.meta.get("retry_count", 0)
            if isinstance(val, (int, float)):
                return max(0, int(val))
        return 0

    @property
    def priority_label(self) -> str:
        return priority_label(self.priority)

    def to_dict(self) -> dict:
        d = asdict(self)
        if isinstance(d.get("meta"), dict) and "cookie" in d["meta"]:
            safe_meta = dict(d["meta"])
            has_ck = bool(safe_meta.pop("cookie", None))
            if has_ck:
                safe_meta["has_cookie"] = True
            d["meta"] = safe_meta
        d["status"] = self.status.value
        d["progress"] = self.progress
        d["priority_label"] = self.priority_label
        d["file_missing"] = self.file_missing
        d["duration"] = self.duration
        d["avg_speed"] = self.avg_speed
        d["retry_count"] = self.retry_count
        return d


@dataclass
class Queue:
    name: str = "default"
    concurrency: int = 4
    priority: int = 0
    speed_limit: int = 0
    default_dir: Optional[str] = None
    on_success: Optional[str] = None
    on_stop: Optional[str] = None


@dataclass
class Schedule:
    id: str = field(default_factory=new_id)
    target: str = ""  # job id or queue name
    kind: str = "at"  # at | daily | weekly | interval
    at: Optional[str] = None  # ISO time or HH:MM
    interval_seconds: int = 0
    days: list = field(default_factory=list)  # weekly: [0..6]
    start: Optional[str] = None  # HH:MM window
    stop: Optional[str] = None
    tz: str = "UTC"
    enabled: bool = True
    queue: str = "default"
    url: Optional[str] = None  # if scheduling a fresh download
    last_fired: float = 0.0  # persisted across restarts
    origin_policy: Optional[dict] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Event:
    type: str
    job_id: Optional[str] = None
    queue: Optional[str] = None
    time: float = field(default_factory=time.time)
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)
