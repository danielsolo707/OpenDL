"""Update checking and release checksum helpers.

OpenDL does not silently self-update. This module only compares versions and
verifies SHA-256 checksum files; installing an update remains an explicit user
action through their package manager or a verified release artifact.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from .. import __version__

DEFAULT_RELEASE_API = "https://api.github.com/repos/danielsolo707/OpenDL/releases/latest"


def parse_version(value: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", value or "")
    return tuple(int(p) for p in parts[:4]) or (0,)


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def check_for_update(url: str | None = None, timeout: float = 5.0) -> dict:
    """Return update status. Network failure is reported, never raised."""
    endpoint = url or os.environ.get("OPENDL_RELEASE_API", DEFAULT_RELEASE_API)
    try:
        req = urllib.request.Request(endpoint, headers={"Accept": "application/vnd.github+json", "User-Agent": "OpenDL"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        latest = str(payload.get("tag_name") or payload.get("name") or "").lstrip("v")
        return {
            "current": __version__,
            "latest": latest or None,
            "update_available": bool(latest and is_newer(latest)),
            "release_url": payload.get("html_url"),
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {
                "current": __version__,
                "latest": None,
                "update_available": False,
                "release_url": None,
                "error": None,
                "message": "No published OpenDL release found yet.",
            }
        return {"current": __version__, "latest": None, "update_available": False, "release_url": None, "error": str(exc)}
    except Exception as exc:  # network, JSON, and HTTP failures are non-fatal
        return {"current": __version__, "latest": None, "update_available": False, "release_url": None, "error": str(exc)}


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(paths: list[str], output: str) -> str:
    lines = [f"{sha256_file(path)}  {os.path.basename(path)}" for path in paths]
    with open(output, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return output


def verify_checksums(checksum_file: str, directory: str | None = None) -> dict:
    base = directory or os.path.dirname(os.path.abspath(checksum_file))
    results = []
    with open(checksum_file, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            expected, _, name = line.partition("  ")
            name = name.strip().lstrip("*")
            path = os.path.join(base, name)
            actual = sha256_file(path) if os.path.exists(path) else None
            results.append({"file": name, "ok": actual == expected.lower(), "expected": expected.lower(), "actual": actual})
    return {"ok": bool(results) and all(r["ok"] for r in results), "files": results}
