"""Event hooks: run shell commands on events (Ario-style). No interactive input."""
from __future__ import annotations

import os
import shlex
import subprocess
from typing import Optional


def run_hook(command: Optional[str], env_extra: Optional[dict] = None, cwd: Optional[str] = None) -> int:
    if not command:
        return 0
    env = os.environ.copy()
    if env_extra:
        for k, v in env_extra.items():
            env[str(k)] = "" if v is None else str(v)
    # run non-interactively
    try:
        if os.name == "nt":
            proc = subprocess.run(["cmd.exe", "/D", "/S", "/C", command], env=env, cwd=cwd or os.getcwd(),
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        else:
            proc = subprocess.run(["/bin/sh", "-c", command], env=env, cwd=cwd or os.getcwd(),
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
        return proc.returncode
    except Exception:
        return 1
