"""Shared Prometheus-style metrics rendering for job statistics."""
from __future__ import annotations


def render_job_metrics(stats: dict) -> str:
    """Render `DownloadManager.stats()` as Prometheus exposition text."""
    s = stats or {}
    return (
        f"opendl_total {s.get('total', 0)}\n"
        f"opendl_active {s.get('active', 0)}\n"
        f"opendl_queued {s.get('queued', 0)}\n"
        f"opendl_paused {s.get('paused', 0)}\n"
        f"opendl_completed {s.get('completed', 0)}\n"
        f"opendl_failed {s.get('failed', 0)}\n"
        f"opendl_canceled {s.get('canceled', 0)}\n"
        f"opendl_downloading_bytes_per_second {s.get('downloading_bytes_per_sec', 0)}\n"
    )
