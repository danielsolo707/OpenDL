#!/usr/bin/env python3
"""Fail when a likely real secret is committed.

Scans git-tracked files for high-confidence credential patterns.
Placeholders, documentation examples and test fixtures are allowlisted.
Run locally with: python scripts/scan_secrets.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("pypi token", re.compile(r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}\b")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai key", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("credential assignment", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|password|token)\s*[:=]\s*['\"]([A-Za-z0-9_\-]{24,})['\"]"
    )),
]
ALLOW = re.compile(
    r"(?i)(change[_-]?me|placeholder|example|dummy|\btest(?:s|ing)?\b|tok-secret|your[_-]|<[^>]+>|x{6,})"
)
SKIP_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".db", ".lock", ".pdf",
    ".woff", ".woff2", ".pyc", ".zip", ".gz", ".tar",
)


def tracked_files() -> list:
    out = subprocess.run(["git", "-C", REPO_ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
    return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]


def scan(path: str) -> list:
    findings = []
    full_path = os.path.join(REPO_ROOT, path)
    try:
        with open(full_path, encoding="utf-8", errors="replace") as f:
            for lineno, line in enumerate(f, 1):
                if ALLOW.search(line):
                    continue
                for name, rx in PATTERNS:
                    if rx.search(line):
                        findings.append((path, lineno, name))
    except OSError:
        pass
    return findings


def main() -> int:
    findings = []
    for path in tracked_files():
        if path.lower().endswith(SKIP_SUFFIXES):
            continue
        findings.extend(scan(path))
    for path, lineno, name in findings:
        print(f"{path}:{lineno}: possible {name}", file=sys.stderr)
    if findings:
        print(f"secret scan failed: {len(findings)} finding(s)", file=sys.stderr)
        return 1
    print("secret scan: clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
