"""Engine protocol."""
from __future__ import annotations

from typing import Callable, Optional, Protocol

ProgressCb = Callable[[int, int], None]  # downloaded, total


class Engine(Protocol):
    name: str

    def download(
        self,
        url: str,
        dest: str,
        *,
        connections: int = 4,
        speed_limit: int = 0,
        retries: int = 3,
        headers: Optional[dict] = None,
        progress: Optional[ProgressCb] = None,
        stop_event=None,
        pause_event=None,
        checksum_type: str = "sha256",
        checksum: Optional[str] = None,
        timeout: int = 30,
    ) -> str: ...
