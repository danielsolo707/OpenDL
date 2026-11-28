"""Data model for OpenDL."""
from __future__ import annotations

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

    @property
    def progress(self) -> float:
        if self.total <= 0:
            return 100.0 if self.status == Status.COMPLETED else 0.0
        return round(min(100.0, self.downloaded * 100.0 / self.total), 2)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["progress"] = self.progress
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
