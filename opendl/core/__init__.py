"""OpenDL core engine primitives, persistence, rate limiting, and scheduler."""
from __future__ import annotations

from .manager import (
    DownloadManager,
    aria2c_available,
    default_db_path,
    default_download_dir,
    default_state_dir,
    ytdlp_available,
)

__all__ = [
    "DownloadManager",
    "aria2c_available",
    "default_db_path",
    "default_download_dir",
    "default_state_dir",
    "ytdlp_available",
]
