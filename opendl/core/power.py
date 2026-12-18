"""Cross-platform zero-dependency OS sleep prevention while downloads are active.

Supports:
- Windows: kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
- macOS:   caffeinate -i -w <pid>
- Linux:   systemd-inhibit --what=idle:sleep --who=OpenDL --why=... sleep infinity
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
from typing import Optional

VALID_PREVENT_SLEEP_MODES = ("off", "active", "non_resumable")

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


class _WindowsPowerBackend:
    def acquire(self) -> None:
        try:
            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
        except Exception:
            pass

    def release(self) -> None:
        try:
            windll = getattr(ctypes, "windll", None)
            if windll is not None:
                windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
        except Exception:
            pass


class _SubprocessPowerBackend:
    def __init__(self, cmd: list[str]) -> None:
        self._cmd = cmd
        self._proc: Optional[subprocess.Popen] = None

    def acquire(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        try:
            self._proc = subprocess.Popen(
                self._cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            self._proc = None

    def release(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:
            pass


class _NoopPowerBackend:
    def acquire(self) -> None:
        pass

    def release(self) -> None:
        pass


def _default_backend():
    if os.name == "nt":
        return _WindowsPowerBackend()
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        return _SubprocessPowerBackend(["caffeinate", "-i", "-w", str(os.getpid())])
    if shutil.which("systemd-inhibit") and shutil.which("sleep"):
        return _SubprocessPowerBackend([
            "systemd-inhibit",
            "--what=idle:sleep",
            "--who=OpenDL",
            "--why=Active download in progress",
            "sleep",
            "infinity",
        ])
    return _NoopPowerBackend()


class SleepInhibitor:
    """Thread-safe, idempotent OS sleep inhibitor controlled by manager state."""

    def __init__(self, backend=None) -> None:
        self._backend = backend if backend is not None else _default_backend()
        self._lock = threading.Lock()
        self._active = False

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def acquire(self) -> None:
        with self._lock:
            if self._active:
                return
            self._backend.acquire()
            self._active = True

    def release(self) -> None:
        with self._lock:
            if not self._active:
                return
            try:
                self._backend.release()
            finally:
                self._active = False

    def update(self, *, mode: str, active_count: int, non_resumable_count: int = 0) -> bool:
        norm = (mode or "off").strip().lower()
        want = False
        if norm == "active":
            want = active_count > 0
        elif norm == "non_resumable":
            want = non_resumable_count > 0
        if want:
            self.acquire()
        else:
            self.release()
        return self.active
