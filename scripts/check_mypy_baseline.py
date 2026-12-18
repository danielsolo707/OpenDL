"""Enforce OpenDL's mypy error baseline and zero-error gate for security-critical modules."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_PATH = os.path.join(ROOT, ".mypy-baseline.json")
ERROR_RE = re.compile(r"^(.+?):(\d+):\s+error:\s+(.+)$")


def _mypy_cmd() -> list[str]:
    if shutil.which("mypy"):
        return ["mypy", "--no-error-summary", "opendl"]
    return [sys.executable, "-m", "mypy", "--no-error-summary", "opendl"]


def main() -> int:
    with open(BASELINE_PATH, encoding="utf-8") as f:
        cfg = json.load(f)

    proc = subprocess.run(
        _mypy_cmd(),
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    errors_by_file: dict[str, list[str]] = {}
    total = 0
    for line in output.splitlines():
        m = ERROR_RE.match(line.strip())
        if not m:
            continue
        rel = m.group(1).replace("\\", "/")
        if rel.startswith("./"):
            rel = rel[2:]
        errors_by_file.setdefault(rel, []).append(line.strip())
        total += 1

    if proc.returncode != 0 and total == 0:
        print("mypy failed to run:", file=sys.stderr)
        print(output, file=sys.stderr)
        return proc.returncode

    plat_caps = cfg.get("max_total_errors", {})
    max_allowed = int(plat_caps.get(sys.platform, plat_caps.get("default", 0)))
    zero_mods = set(cfg.get("zero_error_modules", []))

    failed = False
    for mod in sorted(zero_mods):
        errs = errors_by_file.get(mod, [])
        if errs:
            failed = True
            print(f"FAIL: zero-error security/core module has {len(errs)} mypy error(s): {mod}", file=sys.stderr)
            for e in errs:
                print(f"  {e}", file=sys.stderr)

    if total > max_allowed:
        failed = True
        print(
            f"FAIL: mypy error count increased ({total} > baseline {max_allowed} on {sys.platform})",
            file=sys.stderr,
        )
        for path, errs in sorted(errors_by_file.items()):
            print(f"  {path}: {len(errs)}", file=sys.stderr)

    if failed:
        return 1

    print(
        f"OK: mypy baseline satisfied on {sys.platform} "
        f"({total} <= {max_allowed} total errors; all {len(zero_mods)} security/core modules at 0 errors)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
