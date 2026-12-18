"""Helpers to run OpenDL inside Google Colab (used by scripts/colab_test.py)."""
from __future__ import annotations

import os
import subprocess
import sys

from ..core import DownloadManager


def in_colab() -> bool:
    try:
        import google.colab  # noqa
        return True
    except Exception:
        return bool(os.environ.get("COLAB_RELEASE_TAG") or os.environ.get("COLAB_GPU"))


def ensure_package(package_dir: str = ".") -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", package_dir], check=False)


def make_manager(download_dir: str = "/content/opendl-downloads", **kw) -> DownloadManager:
    os.makedirs(download_dir, exist_ok=True)
    return DownloadManager(download_dir=download_dir, **kw)
