"""Opt-in, local-only telemetry foundation.

Telemetry is OFF by default. Even when explicitly enabled, this module only
appends anonymous aggregate events to a local JSONL file; OpenDL ships no
collection server and performs no network upload. URLs, filenames, tokens,
credentials, and free-form user text are rejected by design.
"""
from __future__ import annotations

import json
import os
import platform
import time

from .. import __version__
from .manager import default_state_dir

ALLOWED_EVENTS = {"app_start", "download_completed", "download_failed", "doctor_run", "update_checked"}
ALLOWED_FIELDS = {"backend", "error_class", "size_bucket", "duration_bucket"}
FORBIDDEN_SUBSTRINGS = ("http://", "https://", "magnet:", "token", "password", "cookie", "/")


def telemetry_enabled() -> bool:
    return os.environ.get("OPENDL_TELEMETRY", "").strip().lower() in {"1", "true", "yes", "on"}


def _clean(value: object) -> str | None:
    text = str(value).strip().lower()[:64]
    if not text or any(fragment in text for fragment in FORBIDDEN_SUBSTRINGS):
        return None
    return text


def record_event(event: str, fields: dict | None = None, state_dir: str | None = None) -> bool:
    """Record one anonymous event locally. Returns False when disabled/rejected."""
    if not telemetry_enabled() or event not in ALLOWED_EVENTS:
        return False
    clean_fields = {}
    for key, value in (fields or {}).items():
        if key in ALLOWED_FIELDS:
            cleaned = _clean(value)
            if cleaned:
                clean_fields[key] = cleaned
    payload = {
        "event": event,
        "time": int(time.time()),
        "version": __version__,
        "os": platform.system().lower(),
        "python": f"{platform.python_version_tuple()[0]}.{platform.python_version_tuple()[1]}",
        "fields": clean_fields,
    }
    directory = state_dir or default_state_dir()
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "telemetry.jsonl")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return True
