"""Filesystem helpers shared by core, web and MCP."""
from __future__ import annotations

import os
import subprocess


def secure_file_permissions(path: str) -> None:
    """Best-effort owner-only permissions for secret files (tokens).

    POSIX: chmod 0600.  Windows: chmod only toggles the read-only bit, so the
    ACL is restricted to the current user with icacls instead.
    """
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    user = os.environ.get("USERNAME") or ""
    if not user:
        return
    try:
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{user}:F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:
        pass
