"""Attractive terminal UI. `rich` if available; plain fallback. No-TTY safe.

Keys (real TTY): q quit, p pause-all, r resume-all, x cancel-all, a add, +/- concurrency, ? help.
"""
from __future__ import annotations

import os
import sys
import time

from .model import Status

try:
    from rich.console import Console, Group
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    _HAS_RICH = False

_STATUS_STYLE = {
    "queued": "yellow", "active": "cyan", "paused": "magenta",
    "completed": "green", "failed": "red", "canceled": "grey50",
}
_STATUS_ICON = {
    "queued": "…", "active": "↓", "paused": "⏸", "completed": "✓", "failed": "✗", "canceled": "⊘",
}


def _human(n: float) -> str:
    n = float(n)
    for u in ("B", "K", "M", "G", "T"):
        if n < 1024:
            return f"{n:.1f}{u}"
        n /= 1024
    return f"{n:.1f}P"


def _bar(pct: float, width: int = 18, color: str = "green") -> "Text | str":
    pct = max(0.0, min(100.0, pct))
    filled = int(round(width * pct / 100))
    bar = "█" * filled + "░" * (width - filled)
    if _HAS_RICH:
        return Text(f"{bar} {pct:>5.1f}%", style=color)
    return f"{bar} {pct:>5.1f}%"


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
    console = Console()
    stats = mgr.stats()
    theme = os.environ.get("OPENDL_THEME", "magenta")

    header = Table.grid(expand=True)
    header.add_column(justify="left"); header.add_column(justify="right")
    title = Text("OpenDL", style=f"bold {theme}") + Text("  unified download manager · humans + agents", style="dim")
    summary = Text.assemble(
        ("● active ", "cyan"), (str(stats["active"]), "bold cyan"), "  ",
        ("⏳ queued ", "yellow"), (str(stats["queued"]), "bold yellow"), "  ",
        ("✓ done ", "green"), (str(stats["completed"]), "bold green"), "  ",
        ("✗ failed ", "red"), (str(stats["failed"]), "bold red"), "  ",
        ("↓ ", "cyan"), (f"{_human(stats['downloading_bytes_per_sec'])}/s", "bold"), "  ",
        ("⇶ ", "dim"), (f"conc={mgr.max_concurrent}", "dim"),
    )
    header.add_row(title, summary)

    table = Table(expand=True, header_style=f"bold {theme}", border_style=theme, pad_edge=True, show_lines=False)
    table.add_column("ID", style="dim", width=14, no_wrap=True)
    table.add_column("File", ratio=3, no_wrap=True)
    table.add_column("Status", width=12, no_wrap=True)
    table.add_column("Progress", width=26, no_wrap=True)
    table.add_column("Speed", width=11, justify="right", no_wrap=True)
    table.add_column("Size", width=10, justify="right", no_wrap=True)

    jobs = mgr.list()
    if not jobs:
        table.add_row("—", Text("no downloads yet — press 'a' or `opendl add`", style="dim"), "", "", "", "")
    for j in jobs:
        st = j.status.value
        style = _STATUS_STYLE.get(st, "white")
        icon = _STATUS_ICON.get(st, "")
        fn = (j.filename or "")[:40]
        speed = f"{_human(j.speed)}/s" if j.speed else "-"
        size = _human(j.total) if j.total else "-"
        barcolor = {"failed": "red", "completed": "green", "paused": "magenta", "canceled": "grey50"}.get(st, "cyan")
        table.add_row(
            j.id[:14], fn,
            Text(f"{icon} {st}", style=style),
            _bar(j.progress, color=barcolor),
            speed, size,
        )

    footer = Text("[q]uit  [p]ause-all  [r]esume-all  [x]cancel-all  [a]dd  [+/-]concurrency  [?]help", style="dim")
    panel = Panel(Group(header, table, footer), title=f"[bold {theme}]OpenDL[/]", border_style=theme, padding=(1, 2))
    console.print(panel)


def search_jobs(mgr, query: str) -> list:
    q = (query or "").lower()
    return [j for j in mgr.list() if q in (j.filename or "").lower() or q in (j.url or "").lower() or q in j.id]


def format_search(mgr, query: str) -> str:
    js = search_jobs(mgr, query)
    return "\\n".join(f"{j.id}  {j.status.value:<10} {j.filename or j.url}" for j in js) or "(no matches)"


def handle_key(mgr, key: str) -> bool:
    """Process one key. Returns False to quit."""
    if not key:
        return True
    k = key.lower()
    if k == "q":
        return False
    if k == "p":
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED):
                mgr.pause(j.id)
    elif k == "r":
        for j in mgr.list():
            if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                mgr.resume(j.id)
    elif k == "x":
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED):
                mgr.cancel(j.id)
    elif k == "+":
        mgr.max_concurrent += 1
    elif k == "-":
        mgr.max_concurrent = max(1, mgr.max_concurrent - 1)
    elif k == "a":
        try:
            url = input("\nadd URL: ").strip()
            if url:
                mgr.add(url)
        except (EOFError, KeyboardInterrupt):
            pass
    elif k == "?":
        print("\nkeys: q p r x a + - ?\n")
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
                print("[q]uit [p]ause-all [r]esume-all [x]cancel-all [+/-]concurrency [a]dd [?]help")
            sys.stdout.flush()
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

