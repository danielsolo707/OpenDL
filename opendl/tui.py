"""Terminal UI. Uses `rich` if available; falls back to plain text. Works without a real TTY.

Keyboard (real TTY): q quit, p pause-all, r resume-all, x cancel-all, +/- concurrency, a add (prompt).
"""
from __future__ import annotations

import os
import sys
import time

from .model import Status

try:
    from rich.console import Console
    from rich.table import Table
    _HAS_RICH = True
except Exception:  # noqa
    _HAS_RICH = False


def _human(n: float) -> str:
    n = float(n)
    for u in ("B", "K", "M", "G", "T"):
        if n < 1024:
            return f"{n:.1f}{u}"
        n /= 1024
    return f"{n:.1f}P"


def render_once(mgr) -> str:
    jobs = mgr.list()
    stats = mgr.stats()
    header = (f"OpenDL  total={stats['total']} active={stats['active']} queued={stats['queued']} "
              f"done={stats['completed']} failed={stats['failed']} speed={_human(stats['downloading_bytes_per_sec'])}/s "
              f"concurrency={mgr.max_concurrent}")
    lines = [header, "-" * 100, f"{'ID':<18}{'FILE':<30}{'STATUS':<11}{'PROG':>7}{'SPEED':>12}{'SIZE':>12}"]
    for j in jobs:
        fn = (j.filename or "")[:28]
        speed = f"{_human(j.speed)}/s" if j.speed else "-"
        size = _human(j.total) if j.total else "-"
        lines.append(f"{j.id:<18}{fn:<30}{j.status.value:<11}{j.progress:>6}%{speed:>12}{size:>12}")
    return "\n".join(lines)


def render_rich(mgr):
    if not _HAS_RICH:
        print(render_once(mgr)); return
    stats = mgr.stats()
    table = Table(title=f"OpenDL active={stats['active']} queued={stats['queued']} done={stats['completed']} "
                        f"speed={_human(stats['downloading_bytes_per_sec'])}/s concurrency={mgr.max_concurrent}")
    for col in ("ID", "File", "Status", "Prog", "Speed", "Size"):
        table.add_column(col)
    for j in mgr.list():
        table.add_row(j.id, (j.filename or "")[:28], j.status.value, f"{j.progress}%",
                      f"{_human(j.speed)}/s" if j.speed else "-", _human(j.total) if j.total else "-")
    Console().print(table)


def handle_key(mgr, key: str) -> bool:
    """Process one key. Returns False to quit."""
    if not key:
        return True
    k = key.lower()
    if k == "q":
        return False
    if k == "p":  # pause active
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED):
                mgr.pause(j.id)
    elif k == "r":  # resume paused/failed/canceled
        for j in mgr.list():
            if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                mgr.resume(j.id)
    elif k == "x":  # cancel active/queued
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED):
                mgr.cancel(j.id)
    elif k == "+":
        mgr.max_concurrent += 1
    elif k == "-":
        mgr.max_concurrent = max(1, mgr.max_concurrent - 1)
    elif k == "a":  # add URL via prompt (real TTY)
        try:
            url = input("\nadd URL: ").strip()
            if url:
                mgr.add(url)
        except (EOFError, KeyboardInterrupt):
            pass
    return True


def _read_key():
    try:
        if os.name == "nt":
            import msvcrt
            if msvcrt.kbhit():
                ch = msvcrt.getch()
                try:
                    return ch.decode(errors="ignore")
                except Exception:
                    return None
            return None
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.read(1)
    except Exception:
        return None
    return None


def run_tui(mgr, interval: float = 1.0):
    try:
        while True:
            sys.stdout.write("\x1b[2J\x1b[H")
            if _HAS_RICH:
                render_rich(mgr)
            else:
                print(render_once(mgr))
            sys.stdout.write("[q]uit [p]ause-all [r]esume-all [x]cancel-all [+/-]concurrency [a]dd")
            sys.stdout.flush()
            # responsive key loop
            end = time.time() + max(0.2, interval)
            while time.time() < end:
                key = _read_key()
                if key and not handle_key(mgr, key):
                    return
                time.sleep(0.02)
    except KeyboardInterrupt:
        pass


def smoke(mgr) -> str:
    return render_once(mgr)
