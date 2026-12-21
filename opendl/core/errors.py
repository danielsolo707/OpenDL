"""Shared download error types and checksum utilities."""
from __future__ import annotations

import hashlib


class DownloadError(Exception):
    pass


class DownloadPaused(Exception):
    """Raised internally when a download cleanly yields on pause."""


class ChecksumMismatchError(DownloadError):
    """Raised when a downloaded file fails checksum verification and has been quarantined."""

    def __init__(
        self,
        message: str,
        *,
        quarantine_path: str,
        checksum_type: str,
        actual: str,
        expected: str,
    ):
        super().__init__(message)
        self.quarantine_path = quarantine_path
        self.checksum_type = checksum_type
        self.actual = actual
        self.expected = expected


def _hasher(kind: str):
    kind = (kind or "sha256").lower().replace("-", "").replace("_", "")
    if kind in ("md5",):
        return hashlib.md5()
    if kind in ("sha1", "sha"):
        return hashlib.sha1()
    if kind in ("sha512",):
        return hashlib.sha512()
    if kind in ("sha256",):
        return hashlib.sha256()
    raise ValueError(f"unsupported checksum type: {kind!r}")


def file_checksum(path: str, kind: str = "sha256") -> str:
    h = _hasher(kind)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def validate_checksum_type(kind: str) -> str:
    """Raise ValueError for an unsupported hash name; return it unchanged."""
    _hasher(kind)
    return kind


def format_user_error(what: str, why: str, next_step: str) -> str:
    """Format a user-facing error with plain-language what / why / next-step lines."""
    lines = [f"Error: {what.strip()}"]
    if why and why.strip():
        lines.append(f"Why: {why.strip()}")
    if next_step and next_step.strip():
        lines.append(f"Next step: {next_step.strip()}")
    return "\n".join(lines)


def format_user_success(summary: str, *, detail: str = "") -> str:
    """Format an important user-facing confirmation line."""
    msg = summary.strip()
    if detail and detail.strip():
        return f"{msg} {detail.strip()}"
    return msg
