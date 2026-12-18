"""Filesystem helpers shared by core, web and MCP."""
from __future__ import annotations

import os
import secrets
import subprocess
import tempfile
import time
from typing import Optional


def _windows_principal() -> str:
    user = (os.environ.get("USERNAME") or "").strip()
    if not user:
        return ""
    domain = (os.environ.get("USERDOMAIN") or "").strip()
    return f"{domain}\\{user}" if domain else user


def secure_file_permissions(path: str) -> None:
    """Best-effort owner-only permissions for secret files (tokens, keys, DB).

    POSIX: chmod 0600. Windows: restrict ACL to the current user with icacls.
    """
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if os.name != "nt":
        return
    principal = _windows_principal()
    if not principal:
        return
    try:
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{principal}:F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:
        pass


def secure_dir_permissions(path: str) -> None:
    """Best-effort owner-only permissions for state directories (0700 / owner ACL)."""
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    if os.name != "nt":
        return
    principal = _windows_principal()
    if not principal:
        return
    try:
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{principal}:(OI)(CI)F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
    except Exception:
        pass


def replace_with_retry(src: str, dst: str, *, retries: int = 8, delay: float = 0.04) -> None:
    """Atomic os.replace with bounded retry for transient Windows PermissionError locks."""
    for attempt in range(max(1, retries)):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt + 1 >= retries:
                raise
            time.sleep(delay * (attempt + 1))


def write_secret_file(path: str, content: str | bytes) -> None:
    """Atomically write secret content with owner-only permissions from creation."""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path) or "."
    os.makedirs(parent, mode=0o700, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    tmp_path = os.path.join(parent, f".{os.path.basename(abs_path)}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp_path, flags, 0o600)
    try:
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        secure_file_permissions(tmp_path)
        replace_with_retry(tmp_path, abs_path)
        secure_file_permissions(abs_path)
    except Exception:
        remove_file_quiet(tmp_path)
        raise


def write_secret_temp_file(
    content: str | bytes,
    *,
    prefix: str = "opendl-sec-",
    suffix: str = ".conf",
    directory: Optional[str] = None,
) -> str:
    """Create an owner-only temporary file containing secret config/headers."""
    data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    target_dir = directory or tempfile.gettempdir()
    os.makedirs(target_dir, mode=0o700, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=target_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
        secure_file_permissions(path)
        return path
    except Exception:
        remove_file_quiet(path)
        raise


def remove_file_quiet(path: Optional[str]) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
