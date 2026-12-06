"""Interactive TUI Control Center (`rich` Live screen when available; plain fallback; no-TTY safe).

Full-featured control from inside the panel (local DownloadManager or RemoteMgr):
  [m/F2] Action Menu   [a] Add / Batch   [s] Sequential 1-by-1   [e] Edit
  [Space] Pause/Resume [c] Cancel   [d] Delete/Purge   [R] Retry [Enter] Details
  [v] Multi-select     [/] Search   [o] Sort   [1..6] Filter     [Tab] Switch Tab
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional

from ..core import default_state_dir
from ..core.model import Queue, Schedule, Status
from ..core.net import format_bytes, format_eta, parse_bytes
from ..core.scheduler import next_fire_for
from .modals import (
    FormField,
    ModalState,
    handle_modal_key,
    hit_style,
    pill,
    render_modal_rich,
    submit_modal_form,
)

try:
    from rich import box
    from rich.align import Align
    from rich.console import Console, Group
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    box = None
    Align = None
    Layout = None
    _HAS_RICH = False

_STATUS_STYLE = {
    "queued": "yellow", "active": "cyan", "paused": "magenta",
    "completed": "green", "failed": "red", "canceled": "grey50",
}
_STATUS_ICON = {
    "queued": "·", "active": "↓", "paused": "=", "completed": "✓", "failed": "✗", "canceled": "-",
}
_THEMES = {
    "magenta": ("magenta", "cyan"),
    "cyber": ("bright_magenta", "bright_cyan"),
    "nord": ("steel_blue1", "cyan"),
    "emerald": ("green", "bright_green"),
    "amber": ("yellow", "bright_yellow"),
}
_THEME_LIST = list(_THEMES.keys())
_BACKENDS = ["auto", "http", "aria2", "ytdlp", "qbittorrent"]
_PROXY_MODES = ["system", "direct", "custom"]
_DUP_POLICIES = ["smart", "resume", "skip", "rename", "overwrite"]
_CSUM_TYPES = ["sha256", "sha1", "md5", "sha512"]
_FILTERS = ("all", "active", "queued", "paused", "failed", "completed")
_SORTS = ("created_desc", "created_asc", "priority", "progress", "speed", "size", "status", "name")
_VIEWS = ("downloads", "queues", "schedules", "events", "settings")


def _human(n: float) -> str:
    return format_bytes(n)


_SPARK = "▁▂▃▄▅▆▇█"


def _sparkline(values: list) -> str:
    """Tiny ASCII sparkline from recent speed samples."""
    if not values:
        return ""
    peak = max(values) or 1.0
    last = len(_SPARK) - 1
    return "".join(_SPARK[min(last, int((max(0.0, float(v)) / peak) * last))] for v in values)


def _bar(pct: float, width: int = 12, color: str = "green") -> "Text | str":
    pct = max(0.0, min(100.0, pct))
    filled = int(round(width * pct / 100))
    bar = "█" * filled + "░" * (width - filled)
    label = f"{bar} {pct:>5.1f}%"
    if _HAS_RICH:
        return Text(label, style=color)
    return label


def _eta_of(j) -> str:
    if j.status != Status.ACTIVE or not j.total or not j.speed or j.speed <= 0:
        return "-"
    return format_eta((j.total - j.downloaded) / j.speed)


class _TuiState:
    def __init__(self, interval: float = 1.0):
        self.selected_idx: int = 0
        self.scroll_offset: int = 0
        self.marked: set[str] = set()
        self.status_filter: str = "all"
        self.sort_by: str = "created_desc"
        self.event_filter: str = "all"
        self.search_query: str = ""
        self.search_mode: bool = False
        self.show_help: bool = False
        self.show_detail: bool = False
        self.view: str = "downloads"
        self.modal: Optional[ModalState] = None
        self.prev_conc: int = 4
        self.interval: float = max(0.2, float(interval))
        self.theme_override: Optional[str] = None
        self.web_server = None
        self.web_url: Optional[str] = None
        self.toast: str = ""
        self.toast_until: float = 0.0
        self.hitboxes: list = []  # (row_1based, x0_1based, x1_1based, hit_tuple)
        self.inspector_tab: str = "overview"  # overview | segments | events
        self.visual_anchor: Optional[int] = None
        self.speed_samples: list = []
        self.last_speed_sample: float = 0.0
        self.focus: str = "list"  # list | inspector
        self.header_collapsed: bool = False
        self.filters_collapsed: bool = False
        self.density: str = "comfortable"  # comfortable | compact
        self.columns: set = {"speed", "size", "eta", "queue"}

    def notify(self, msg: str, ttl: float = 4.5) -> None:
        self.toast = msg
        self.toast_until = time.time() + ttl


def _mgr_config(mgr) -> dict:
    if hasattr(mgr, "get_config"):
        try:
            return mgr.get_config()
        except Exception:
            pass
    return {
        "download_dir": getattr(mgr, "download_dir", "."),
        "max_concurrent": getattr(mgr, "max_concurrent", 4),
        "default_connections": getattr(mgr, "default_connections", 4),
        "backend": getattr(mgr, "backend", "auto"),
        "speed_limit": getattr(mgr, "speed_limit", 0),
        "auto_categorize": getattr(mgr, "auto_categorize", True),
        "tui_theme": getattr(mgr, "tui_theme", os.environ.get("OPENDL_THEME", "magenta")),
        "domain_limits": {},
        "domain_auth": {},
    }


_TUI_PREFS_FILE = "tui_prefs.json"
_TUI_PREF_FIELDS = ("view", "status_filter", "sort_by", "inspector_tab", "density", "header_collapsed", "filters_collapsed")


def _tui_prefs_path() -> str:
    return os.path.join(default_state_dir(), _TUI_PREFS_FILE)


def _load_tui_prefs(path: Optional[str] = None) -> dict:
    try:
        with open(path or _tui_prefs_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _apply_tui_prefs(state: _TuiState, prefs: dict) -> None:
    if not isinstance(prefs, dict):
        return
    if prefs.get("view") in _VIEWS:
        state.view = prefs["view"]
    if isinstance(prefs.get("status_filter"), str):
        state.status_filter = prefs["status_filter"]
    if prefs.get("sort_by") in _SORTS:
        state.sort_by = prefs["sort_by"]
    if prefs.get("inspector_tab") in ("overview", "segments", "events"):
        state.inspector_tab = prefs["inspector_tab"]
    if prefs.get("density") in ("comfortable", "compact"):
        state.density = prefs["density"]
    state.header_collapsed = bool(prefs.get("header_collapsed", False))
    state.filters_collapsed = bool(prefs.get("filters_collapsed", False))
    cols = prefs.get("columns")
    if isinstance(cols, list):
        state.columns = {c for c in cols if c in ("speed", "size", "eta", "queue")}


def _save_tui_prefs(state: _TuiState, path: Optional[str] = None) -> None:
    data = {k: getattr(state, k) for k in _TUI_PREF_FIELDS}
    data["columns"] = sorted(state.columns)
    p = path or _tui_prefs_path()
    tmp = p + ".tmp"
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, p)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _sorted_jobs(jobs: list, sort_by: str) -> list:
    if sort_by == "created_asc":
        return sorted(jobs, key=lambda j: getattr(j, "created", 0) or 0)
    if sort_by == "priority":
        return sorted(jobs, key=lambda j: (-(getattr(j, "priority", 0) or 0), getattr(j, "created", 0) or 0))
    if sort_by == "progress":
        return sorted(jobs, key=lambda j: -(getattr(j, "progress", 0.0) or 0.0))
    if sort_by == "speed":
        return sorted(jobs, key=lambda j: -(getattr(j, "speed", 0.0) or 0.0))
    if sort_by == "size":
        return sorted(jobs, key=lambda j: -(getattr(j, "total", 0) or 0))
    if sort_by == "status":
        return sorted(jobs, key=lambda j: j.status.value)
    if sort_by == "name":
        return sorted(jobs, key=lambda j: (j.filename or j.url or "").lower())
    return sorted(jobs, key=lambda j: -(getattr(j, "created", 0) or 0))


def _filtered_jobs(mgr, state: Optional[_TuiState] = None) -> list:
    jobs = mgr.list()
    if state is None:
        return jobs
    if state.status_filter != "all":
        jobs = [j for j in jobs if j.status.value == state.status_filter]
    if state.search_query:
        q = state.search_query.lower()
        jobs = [
            j for j in jobs
            if q in (j.filename or "").lower() or q in (j.url or "").lower() or q in j.id.lower()
        ]
    return _sorted_jobs(jobs, state.sort_by)


def _as_schedule(obj) -> Schedule:
    if isinstance(obj, Schedule):
        return obj
    data = obj if isinstance(obj, dict) else getattr(obj, "__dict__", {})
    fields = {k: data.get(k) for k in Schedule.__dataclass_fields__ if k in data}
    return Schedule(**fields)


def _next_fire_label(obj) -> str:
    try:
        nxt = next_fire_for(_as_schedule(obj))
    except Exception:
        return "-"
    return nxt.strftime("%m-%d %H:%M") if nxt else "-"


def _settings_rows(mgr, state: _TuiState, cfg: dict) -> list[dict]:
    dom_lim = cfg.get("domain_limits") or {}
    dom_auth = cfg.get("domain_auth") or {}
    seq_on = (mgr.max_concurrent == 1)
    rows = [
        {"key": "max_concurrent", "label": "Max Concurrent", "val": str(mgr.max_concurrent), "kind": "num"},
        {"key": "sequential", "label": "Sequential Mode (1-by-1)", "val": "ON (conc=1)" if seq_on else "OFF", "kind": "toggle"},
        {"key": "speed_limit", "label": "Global Speed Limit", "val": _human(cfg.get("speed_limit", 0)) + "/s" if cfg.get("speed_limit") else "unlimited", "kind": "form"},
        {"key": "default_connections", "label": "Default Connections", "val": str(cfg.get("default_connections", 4)), "kind": "num"},
        {"key": "backend", "label": "Default Backend", "val": str(cfg.get("backend", "auto")), "kind": "cycle"},
        {"key": "proxy_mode", "label": "Proxy Mode", "val": str(cfg.get("proxy_mode", "system")) + (f" ({cfg.get('proxy_url')})" if cfg.get("proxy_mode") == "custom" and cfg.get("proxy_url") else ""), "kind": "cycle"},
        {"key": "duplicate_policy", "label": "Duplicate URL Policy", "val": str(cfg.get("duplicate_policy", "smart")), "kind": "cycle"},
        {"key": "download_dir", "label": "Download Directory", "val": str(cfg.get("download_dir", ".")), "kind": "form"},
        {"key": "auto_categorize", "label": "Auto Categorize", "val": "ON" if cfg.get("auto_categorize", True) else "OFF", "kind": "toggle"},
        {"key": "tui_theme", "label": "TUI Theme", "val": str(state.theme_override or cfg.get("tui_theme", "magenta")), "kind": "cycle"},
        {"key": "table_options", "label": "Table Columns & Density", "val": f"{state.density} · " + ",".join(sorted(state.columns)), "kind": "action"},
        {"key": "interval", "label": "Refresh Interval", "val": f"{state.interval:.2f}s", "kind": "cycle"},
        {"key": "domain_limit", "label": "Per-Domain Speed Limit", "val": ", ".join(f"{k}={_human(v)}/s" for k, v in dom_lim.items()) or "(none)", "kind": "form"},
        {"key": "domain_auth", "label": "Per-Domain Auth / TLS", "val": ", ".join(dom_auth.keys()) or "(none)", "kind": "form"},
        {"key": "purge_done", "label": "Clear Finished Jobs", "val": "Run action…", "kind": "action"},
    ]
    if hasattr(mgr, "worker_id"):  # local DownloadManager
        rows.append({
            "key": "web_server",
            "label": "Local Web Dashboard",
            "val": f"RUNNING at {state.web_url}" if state.web_server else "STOPPED (Enter to start)",
            "kind": "action",
        })
    return rows


def render_once(mgr) -> str:
    jobs = mgr.list()
    stats = mgr.stats()
    header = (
        f"OpenDL  total={stats['total']} active={stats['active']} queued={stats['queued']} "
        f"paused={stats.get('paused', 0)} done={stats['completed']} failed={stats['failed']} "
        f"speed={_human(stats['downloading_bytes_per_sec'])}/s concurrency={mgr.max_concurrent}"
    )
    lines = [header, "-" * 100, f"{'ID':<18}{'FILE':<28}{'STATUS':<11}{'PROG':>7}{'SPEED':>11}{'SIZE':>10} {'ETA':>7}"]
    for j in jobs:
        fn = (j.filename or j.url or "")[:26]
        speed = f"{_human(j.speed)}/s" if j.speed else "-"
        size = _human(j.total) if j.total else "-"
        lines.append(f"{j.id:<18}{fn:<28}{j.status.value:<11}{j.progress:>6}%{speed:>11}{size:>10} {_eta_of(j):>7}")
    return "\n".join(lines)


def _clamp_scroll(state: _TuiState, total_items: int, visible_rows: int) -> None:
    if total_items <= 0:
        state.selected_idx = 0
        state.scroll_offset = 0
        return
    state.selected_idx = max(0, min(state.selected_idx, total_items - 1))
    if state.selected_idx < state.scroll_offset:
        state.scroll_offset = state.selected_idx
    elif state.selected_idx >= state.scroll_offset + visible_rows:
        state.scroll_offset = state.selected_idx - visible_rows + 1
    state.scroll_offset = max(0, min(state.scroll_offset, max(0, total_items - visible_rows)))


def _extend_visual(mgr, state: _TuiState) -> None:
    """While VISUAL mode is active, mirror the anchor..cursor range into `marked`."""
    if state.visual_anchor is None:
        return
    jobs = _filtered_jobs(mgr, state)
    if not jobs:
        return
    anchor = max(0, min(state.visual_anchor, len(jobs) - 1))
    cursor = max(0, min(state.selected_idx, len(jobs) - 1))
    lo, hi = sorted((anchor, cursor))
    state.marked = {j.id for j in jobs[lo:hi + 1]}


def _update_hitboxes(renderable, state: _TuiState, width: int, height: int) -> None:
    try:
        from rich.cells import cell_len
        con = Console(file=io.StringIO(), width=width, height=height, force_terminal=True, color_system=None)
        lines = con.render_lines(renderable, con.options.update(width=width, height=height), pad=True)
        boxes: list = []
        for r_idx, segs in enumerate(lines, 1):
            x = 1
            for seg in segs:
                w = cell_len(seg.text)
                if w > 0 and seg.style and seg.style.meta and "hit" in seg.style.meta:
                    hit = seg.style.meta["hit"]
                    if boxes and boxes[-1][0] == r_idx and boxes[-1][2] + 1 == x and boxes[-1][3] == hit:
                        r0, x0, _, h0 = boxes[-1]
                        boxes[-1] = (r0, x0, x + w - 1, h0)
                    else:
                        boxes.append((r_idx, x, x + w - 1, hit))
                x += w
        state.hitboxes = boxes
    except Exception:
        pass


def _short_dir(path: str, max_len: int = 26) -> str:
    raw = str(path or ".").strip() or "."
    home = os.path.abspath(os.path.expanduser("~"))
    try:
        abs_p = os.path.abspath(os.path.expanduser(raw))
        if abs_p == home:
            disp = "~"
        elif abs_p.startswith(home + os.sep):
            disp = "~" + os.sep + abs_p[len(home) + 1:]
        else:
            disp = abs_p
    except Exception:
        disp = raw
    if len(disp) <= max_len:
        return disp
    tail = max(8, max_len - 4)
    return disp[:3] + "…" + disp[-tail:]


def _preset_download_dirs() -> list[dict]:
    home = os.path.abspath(os.path.expanduser("~"))
    proj_dl = os.path.join(default_state_dir(), "Downloads")
    candidates = [
        ("Downloads", os.path.join(home, "Downloads")),
        ("Desktop", os.path.join(home, "Desktop")),
        ("Documents", os.path.join(home, "Documents")),
        ("Videos", os.path.join(home, "Videos")),
        ("Project/Downloads", proj_dl),
    ]
    out, seen = [], set()
    for lbl, p in candidates:
        ap = os.path.abspath(p)
        key = os.path.normcase(ap)
        if key in seen:
            continue
        if lbl == "Videos" and not os.path.isdir(ap):
            continue
        seen.add(key)
        out.append({"label": lbl, "path": ap})
    return out


def _list_dir_entries(browse_dir: str) -> tuple[str, list[dict]]:
    if browse_dir == "__DRIVES__" and os.name == "nt":
        items = []
        try:
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if mask & (1 << i):
                    drv = f"{chr(65 + i)}:\\"
                    items.append({"label": f"Drive {drv}", "path": drv, "kind": "dir"})
        except Exception:
            for ch in "CDEFGH":
                drv = f"{ch}:\\"
                if os.path.isdir(drv):
                    items.append({"label": f"Drive {drv}", "path": drv, "kind": "dir"})
        return "Computer Drives", items

    cur = os.path.abspath(os.path.expanduser(str(browse_dir or ".")))
    while cur and not os.path.isdir(cur):
        nxt = os.path.dirname(cur)
        if nxt == cur:
            cur = os.path.abspath(os.path.expanduser("~"))
            break
        cur = nxt
    items = []
    parent = os.path.dirname(cur)
    if parent and parent != cur:
        items.append({"label": "..  (Parent Folder)", "path": parent, "kind": "up"})
    elif os.name == "nt":
        items.append({"label": "..  (All Drives)", "path": "__DRIVES__", "kind": "up"})
    try:
        names = sorted(
            (n for n in os.listdir(cur) if not n.startswith(".") and not n.startswith("$")),
            key=lambda s: s.lower(),
        )
        for name in names:
            full = os.path.join(cur, name)
            try:
                if os.path.isdir(full):
                    items.append({"label": f"> {name}", "path": full, "kind": "dir"})
            except OSError:
                continue
    except OSError:
        pass
    return cur, items


def _find_hitbox(state: _TuiState, col: int, row: int):
    for r, x0, x1, hit in state.hitboxes:
        if r == row and x0 <= col <= x1:
            return hit
    return None


def _ui_btn(label: str, hit: tuple, variant: str = "link", accent: str = "cyan") -> "Text":
    """Render a crisp clickable action control (solid for primary/warn, clean hotkey link otherwise)."""
    if variant == "primary":
        return pill(f" {label} ", hit, style="bold #0d1117 on #3fb950")
    if variant == "accent":
        return pill(f" {label} ", hit, style=f"bold #0d1117 on {accent}")
    if variant == "warn":
        return pill(f" {label} ", hit, style="bold #0d1117 on #d29922")
    if variant == "danger":
        return Text.assemble((f" {label} ", hit_style("bold #ff7b72", hit)))
    if "[" in label and label.endswith("]"):
        head, tail = label.rsplit("[", 1)
        return Text.assemble(
            (f" {head}", hit_style("grey85", hit)),
            (f"[{tail} ", hit_style(f"bold {accent}", hit)),
        )
    return Text.assemble((f" {label} ", hit_style("grey85", hit)))


def _mode_line_visible(state: _TuiState) -> bool:
    return (
        state.visual_anchor is not None
        or bool(state.marked)
        or state.focus == "inspector"
        or bool(state.search_query)
    )


def _mode_line(state: _TuiState, mgr) -> "Text":
    mode = "VISUAL" if state.visual_anchor is not None else "NORMAL"
    bits = [f"-- {mode} --", str(state.view).upper()]
    if state.focus == "inspector":
        bits.append("focus:insp")
    if state.marked:
        bits.append(f"marked:{len(state.marked)}")
    if state.view == "downloads":
        bits.append(f"filter:{state.status_filter}")
        bits.append(f"sort:{state.sort_by}")
    if state.search_query:
        bits.append(f"search:{state.search_query}")
    bits.append(f"conc:{getattr(mgr, 'max_concurrent', 4)}")
    bits.append(f"tick:{state.interval:.2f}s")
    return Text("  ·  ".join(bits), style="grey54")


def _build_footer_bar(state: _TuiState, mgr, accent2: str, width: int) -> tuple["Text", int]:
    if state.view == "queues":
        btns = [
            ("+ New Queue [n]", ("key", "n"), "primary"),
            ("Pause/Res [Space]", ("key", " "), "link"),
            ("Delete [d]", ("key", "d"), "danger"),
            ("More [:]", ("key", ":"), "link"),
            ("Quit [q]", ("key", "q"), "link"),
        ]
    elif state.view == "schedules":
        btns = [
            ("+ New Sched [n]", ("key", "n"), "primary"),
            ("On/Off [Space]", ("key", " "), "link"),
            ("Delete [d]", ("key", "d"), "danger"),
            ("More [:]", ("key", ":"), "link"),
            ("Quit [q]", ("key", "q"), "link"),
        ]
    elif state.view == "events":
        btns = [
            ("Filter [f]", ("key", "f"), "accent"),
            ("Inspect JSON [Enter]", ("key", "\r"), "link"),
            ("More [:]", ("key", ":"), "link"),
            ("Quit [q]", ("key", "q"), "link"),
        ]
    elif state.view == "settings":
        btns = [
            ("Edit/Run [Enter]", ("key", "\r"), "primary"),
            ("Prev [Left]", ("key", "LEFT"), "link"),
            ("Next [Right]", ("key", "RIGHT"), "link"),
            ("Downloads [Esc]", ("tab", "downloads"), "link"),
            ("More [:]", ("key", ":"), "link"),
            ("Quit [q]", ("key", "q"), "link"),
        ]
    else:
        btns = [
            ("+ Add [a]", ("key", "a"), "primary"),
            ("Play [Space]", ("key", " "), "link"),
            ("Del [d]", ("key", "d"), "danger"),
            ("Menu [m]", ("key", "m"), "link"),
            ("More [:]", ("key", ":"), "link"),
            ("Quit [q]", ("key", "q"), "link"),
        ]
    bar = Text()
    sep = " " if width < 100 else "·"
    max_w = max(36, width - 4)
    cur_w = 0
    lines = 1
    for idx_b, (lbl, hit, var) in enumerate(btns):
        rendered = _ui_btn(lbl, hit, variant=var, accent=accent2)
        pw = len(rendered.plain)
        need = pw + (len(sep) if cur_w > 0 else 0)
        if cur_w > 0 and cur_w + need > max_w:
            bar.append("\n")
            cur_w = 0
            lines += 1
        elif cur_w > 0:
            bar.append(sep, style="grey35")
            cur_w += len(sep)
        bar.append_text(rendered)
        cur_w += pw
    if _mode_line_visible(state):
        bar.append("\n")
        mode = _mode_line(state, mgr)
        mode.truncate(max(10, width - 4), overflow="ellipsis")
        bar.append_text(mode)
        lines += 1
    return bar, lines


def _build_header_panel(mgr, state: _TuiState, stats: dict, theme: str, accent2: str, width: int, spark: str = "") -> "Panel":
    top_grid = Table.grid(expand=True)
    top_grid.add_column(justify="left", ratio=1)
    top_grid.add_column(justify="right", no_wrap=True)
    brand = Text.assemble(
        ("◆ OpenDL", f"bold {theme}"),
        ("  Control Center  ", "grey54") if width >= 92 else ("  ", ""),
    )
    if spark and width >= 110:
        brand.append("  " + spark, style=accent2)
    conc_pill = (
        pill(" SEQ 1-BY-1 ", ("key", "s"), style="bold #0d1117 on #d29922")
        if mgr.max_concurrent == 1
        else pill(f" conc {mgr.max_concurrent} ", ("key", "s"), style="grey66")
    )

    failed_n = stats.get("failed", 0)
    if width < 92:
        summary = Text.assemble(
            ("↓ ", "grey54"), (f"{_human(stats['downloading_bytes_per_sec'])}/s", f"bold {accent2}"),
            ("  ·  active ", "grey54"), (f"{stats['active']}", f"bold {accent2}" if stats["active"] else "grey74"),
            ("  ·  queued ", "grey54"), (f"{stats['queued']}", "bold yellow" if stats["queued"] else "grey74"),
        )
    else:
        summary = Text.assemble(
            ("active ", "grey54"), (f"{stats['active']}", f"bold {accent2}" if stats["active"] else "grey74"),
            ("  ·  queued ", "grey54"), (f"{stats['queued']}", "bold yellow" if stats["queued"] else "grey74"),
            ("  ·  paused ", "grey54"), (f"{stats.get('paused', 0)}", "bold magenta" if stats.get("paused") else "grey74"),
            ("  ·  done ", "grey54"), (f"{stats['completed']}", "bold #3fb950" if stats["completed"] else "grey74"),
            ("  ·  failed ", "grey54") if failed_n else ("", ""),
            (f"{failed_n}", "bold #ff7b72") if failed_n else ("", ""),
            ("  ·  ", "grey35"), (f"{_human(stats['downloading_bytes_per_sec'])}/s", f"bold {accent2}" if stats["downloading_bytes_per_sec"] else "bold grey85"),
        )
    summary.append("   ")
    summary.append_text(conc_pill)
    top_grid.add_row(brand, summary)

    nav_grid = Table.grid(expand=True)
    nav_grid.add_column(justify="left", ratio=1)
    nav_grid.add_column(justify="right", no_wrap=True)
    tabs = Text()
    tabs.append_text(pill(
        " ▸ " if state.header_collapsed else " ▾ ",
        ("header_toggle", True), style="bold grey62",
    ))
    tabs.append(" ")
    if state.header_collapsed:
        tabs.append_text(pill(f" {state.view.upper()} ", ("header_toggle", True),
                              style=f"bold #0d1117 on {theme}"))
    else:
        for idx, v in enumerate(_VIEWS):
            is_cur = (v == state.view)
            lbl = f" {v.upper()} " if is_cur else v.upper()
            st = f"bold #0d1117 on {theme}" if is_cur else "grey58"
            tabs.append_text(pill(lbl, ("tab", v), style=st))
            if idx < len(_VIEWS) - 1:
                tabs.append("   " if width >= 100 else "  ")
    quick_r = Text()
    if width >= 94:
        quick_r = Text.assemble(
            _ui_btn("Menu [m]", ("key", "m"), variant="link", accent=accent2),
            ("·", "grey35"),
            _ui_btn("Help [?]", ("key", "?"), variant="link", accent=accent2),
        )
    nav_grid.add_row(tabs, quick_r)
    return Panel(Group(top_grid, nav_grid), border_style=theme, box=box.ROUNDED, padding=(0, 1))


def _job_segment_pcts(job) -> list:
    """Per-segment completion percentages read from .opendl (v2 spans) or legacy parts."""
    dest = getattr(job, "dest", None)
    if not dest:
        return []
    try:
        with open(dest + ".opendl", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return []
    out = []
    spans = meta.get("spans") if isinstance(meta, dict) else None
    if isinstance(spans, list):
        for sp in spans:
            if isinstance(sp, (list, tuple)) and len(sp) == 3:
                s, done, e = int(sp[0]), int(sp[1]), int(sp[2])
                want = max(1, e - s + 1)
                out.append(max(0.0, min(100.0, done * 100.0 / want)))
    if not out and isinstance(meta, dict) and isinstance(meta.get("segments"), list):
        parts_dir = dest + ".opendl-parts"
        for bounds in meta["segments"]:
            if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
                s, e = int(bounds[0]), int(bounds[1])
                segfile = os.path.join(parts_dir, f"seg_{len(out):06d}")
                have = os.path.getsize(segfile) if os.path.isfile(segfile) else 0
                out.append(max(0.0, min(100.0, have * 100.0 / max(1, e - s + 1))))
    return out


def _inspector_segments(job, bar_w: int, accent2: str):
    segs = _job_segment_pcts(job)
    if not segs:
        return Text("No segment metadata on disk yet (.opendl).", style="dim")
    tbl = Table.grid(padding=(0, 1), expand=True)
    tbl.add_column(width=8, style="dim")
    tbl.add_column(ratio=1)
    for i, pct in enumerate(segs[:8], 1):
        tbl.add_row(f"Seg {i}", Text.assemble(
            _bar(pct, width=max(6, bar_w - 4), color=accent2), f" {pct:5.1f}%"))
    if len(segs) > 8:
        tbl.add_row("", Text(f"+{len(segs) - 8} more segments", style="dim"))
    return tbl


def _inspector_events(mgr, job, accent2: str):
    evs = []
    if hasattr(mgr, "store"):
        evs = [e for e in mgr.store.list_events(200) if e.get("job_id") == job.id][:6]
    if not evs:
        return Text("No events recorded for this job yet.", style="dim")
    tbl = Table.grid(padding=(0, 1), expand=True)
    tbl.add_column(width=17, style="dim")
    tbl.add_column(ratio=1)
    for e in evs:
        ts = e.get("time")
        ts_s = time.strftime("%m-%d %H:%M:%S", time.localtime(ts)) if isinstance(ts, (int, float)) else "-"
        detail = ""
        try:
            d = json.loads(e.get("data") or "{}")
            if isinstance(d, dict) and d.get("error"):
                detail = str(d["error"])[:30]
        except Exception:
            pass
        tbl.add_row(ts_s, Text(f"{e.get('type', '')} {detail}".strip(),
                               style="red" if detail else accent2))
    return tbl


def _build_inspector_panel(mgr, state: _TuiState, theme: str, accent2: str, width: int) -> "Panel":
    if state.view == "queues":
        qs = mgr.list_queues() if hasattr(mgr, "list_queues") else []
        if not qs:
            return Panel(Text("No queues.", style="dim"), title=f"[bold {accent2}]Queue Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2))
        idx = max(0, min(state.selected_idx, len(qs) - 1))
        q = qs[idx]
        qd = q if isinstance(q, dict) else q.__dict__
        qn = str(qd.get("name", "default"))
        conc = int(qd.get("concurrency", 4))
        sl = int(qd.get("speed_limit", 0))
        qjobs = [j for j in mgr.list() if j.queue == qn]
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=14, style="dim")
        kv.add_column(ratio=1)
        kv.add_row("Queue", Text(qn, style=f"bold {accent2}"))
        kv.add_row("Concurrency", Text(f"{conc} {'(Sequential 1-by-1)' if conc == 1 else '(Parallel)'}", style="yellow" if conc == 1 else "white"))
        kv.add_row("Priority", str(qd.get("priority", 0)))
        kv.add_row("Speed Limit", _human(sl) + "/s" if sl else "unlimited")
        kv.add_row("Default Dir", str(qd.get("default_dir") or "-"))
        kv.add_row("Jobs in Queue", f"{len(qjobs)} total ({sum(1 for j in qjobs if j.status == Status.ACTIVE)} active, {sum(1 for j in qjobs if j.status == Status.QUEUED)} queued)")
        kv.add_row("On Success", str(qd.get("on_success") or "-"))
        kv.add_row("On Stop", str(qd.get("on_stop") or "-"))
        acts = Text.assemble(
            _ui_btn("Edit Queue [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Toggle Seq [s]", ("key", "s"), variant="warn" if conc == 1 else "link", accent=accent2), ("\n\n", ""),
            _ui_btn("Pause/Res [Space]", ("key", " "), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Delete Queue [d]", ("key", "d"), variant="danger", accent=accent2),
        )
        return Panel(Group(kv, Text(""), acts), title=f"[bold {accent2}]Queue · {qn}[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2))

    if state.view == "schedules":
        ss = mgr.list_schedules() if hasattr(mgr, "list_schedules") else []
        if not ss:
            return Panel(
                Group(Text("No schedule selected.\n", style="dim"), _ui_btn("+ Create Schedule [n]", ("key", "n"), variant="primary", accent=accent2)),
                title=f"[bold {accent2}]Schedule Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2),
            )
        idx = max(0, min(state.selected_idx, len(ss) - 1))
        sd = ss[idx] if isinstance(ss[idx], dict) else ss[idx].to_dict()
        en = bool(sd.get("enabled", True))
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=14, style="dim")
        kv.add_column(ratio=1)
        kv.add_row("ID", str(sd.get("id", ""))[:12])
        kv.add_row("Kind", str(sd.get("kind", "")))
        kv.add_row("Enabled", Text("YES (Active)" if en else "NO (Disabled)", style="bold green" if en else "bold red"))
        kv.add_row("Time / Int", str(sd.get("at") or f"{sd.get('interval_seconds', 0)}s"))
        kv.add_row("Window", f"{sd.get('start') or '-'} → {sd.get('stop') or '-'}")
        kv.add_row("Timezone", str(sd.get("tz") or "local"))
        kv.add_row("Next fire", Text(_next_fire_label(ss[idx]), style=accent2))
        kv.add_row("Target / URL", str(sd.get("url") or sd.get("target") or "-"))
        acts = Text.assemble(
            _ui_btn("Enable [Space]" if not en else "Disable [Space]", ("key", " "), variant="primary" if not en else "danger", accent=accent2), (" · ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        )
        return Panel(Group(kv, Text(""), acts), title=f"[bold {accent2}]Schedule Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2))

    if state.view == "events":
        evs = mgr.store.list_events(100) if hasattr(mgr, "store") else []
        if state.event_filter != "all":
            evs = [e for e in evs if state.event_filter in str(e.get("type", "")).lower()]
        if not evs:
            return Panel(Text("No events matching filter.", style="dim"), title=f"[bold {accent2}]Event Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2))
        idx = max(0, min(state.selected_idx, len(evs) - 1))
        ev = evs[idx]
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=12, style="dim")
        kv.add_column(ratio=1)
        for k2, v2 in ev.items():
            kv.add_row(str(k2), json.dumps(v2, ensure_ascii=False) if isinstance(v2, (dict, list)) else str(v2))
        return Panel(
            Group(kv, Text(""), _ui_btn("Open Full JSON Modal [Enter]", ("key", "\r"), variant="accent", accent=accent2)),
            title=f"[bold {accent2}]Event Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2),
        )

    # Downloads Live Inspector
    jobs = _filtered_jobs(mgr, state)
    if not jobs:
        return Panel(
            Group(
                Text("No download selected.\n\nClick '+ Add' below or press [a] to add URLs or a batch file.", style="dim"),
                Text(""),
                Text.assemble(
                    _ui_btn("+ Add Download(s)", ("key", "a"), variant="primary", accent=accent2),
                    ("  ", ""),
                    _ui_btn("Save Folder [f]", ("inspector_cmd", "open_folder_picker"), variant="link", accent=accent2),
                ),
            ),
            title=f"[bold {accent2}]Live Inspector[/]", border_style=accent2, box=box.ROUNDED, padding=(1, 2),
        )
    idx = max(0, min(state.selected_idx, len(jobs) - 1))
    sj = jobs[idx]
    st = sj.status.value
    st_col = _STATUS_STYLE.get(st, "white")
    bar_w = max(14, min(26, width // 6))
    sl_val = getattr(sj, "speed_limit", 0)
    kv = Table.grid(padding=(0, 1), expand=True)
    kv.add_column(width=12, style="dim")
    kv.add_column(ratio=1)
    kv.add_row("File", Text(sj.filename or "-", style="bold white"))
    kv.add_row("Status", Text(f"{_STATUS_ICON.get(st, '')} {st.upper()}", style=f"bold {st_col}"))
    kv.add_row("Progress", Text.assemble(_bar(sj.progress, width=bar_w, color=st_col), ("  ", ""), f"{_human(sj.downloaded)} / {_human(sj.total) if sj.total else '?'}"))
    kv.add_row("Speed / ETA", f"{_human(sj.speed)}/s · ETA {_eta_of(sj)}" if sj.speed else "-")
    kv.add_row("Limit", _human(sl_val) + "/s" if sl_val else "unlimited")
    kv.add_row("Queue/Prio", f"{sj.queue} (prio {getattr(sj, 'priority', 0)})")
    kv.add_row("Engine", f"{sj.backend} ({sj.protocol}, {getattr(sj, 'connections', 4)} conns)")
    kv.add_row("Category", str(sj.category or "-"))
    kv.add_row("Checksum", f"{getattr(sj, 'checksum_type', 'sha256')}: {getattr(sj, 'checksum', None) or '-'}")
    kv.add_row("URL", Text(sj.url, style=accent2))
    kv.add_row("Dest", Text(str(sj.dest or "-"), style="dim"))
    if sj.error:
        kv.add_row("Error", Text(sj.error, style="bold red"))

    acts = Table.grid(padding=(0, 1), expand=False)
    acts.add_column(no_wrap=True)
    acts.add_column(no_wrap=True)
    acts.add_row(
        _ui_btn("Pause/Res [Space]", ("key", " "), variant="link", accent=accent2),
        _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2),
    )
    acts.add_row(
        _ui_btn("Verify Hash", ("inspector_cmd", "verify_checksum"), variant="accent", accent=accent2),
        _ui_btn("Info [Enter]", ("key", "\r"), variant="link", accent=accent2),
    )
    acts.add_row(
        _ui_btn("Retry [R]", ("key", "R"), variant="link", accent=accent2),
        _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
    )
    tabs = Text()
    if state.focus == "inspector":
        tabs.append("◉ ", style=f"bold {accent2}")
    for name in ("overview", "segments", "events"):
        cur = state.inspector_tab == name
        tabs.append_text(pill(
            f" {name.title()} ", ("inspector_tab", name),
            style=f"bold #0d1117 on {accent2}" if cur else "grey58",
        ))
        tabs.append("  ")
    if state.inspector_tab == "segments":
        content = _inspector_segments(sj, bar_w, accent2)
    elif state.inspector_tab == "events":
        content = _inspector_events(mgr, sj, accent2)
    else:
        content = Group(kv, Text(""), acts)
    return Panel(Group(tabs, Text(""), content), title=f"[bold {accent2}]Inspector · {sj.id[:8]}[/]", border_style=accent2, box=box.ROUNDED, padding=(0, 1))


def build_rich_renderable(
    mgr,
    state: Optional[_TuiState] = None,
    term_width: Optional[int] = None,
    term_height: Optional[int] = None,
):
    state = state or _TuiState()
    sz = shutil.get_terminal_size((110, 30))
    width = term_width or sz.columns
    height = term_height or sz.lines
    cfg = _mgr_config(mgr)
    theme_name = (state.theme_override or cfg.get("tui_theme") or os.environ.get("OPENDL_THEME", "magenta")).lower()
    theme, accent2 = _THEMES.get(theme_name, (theme_name, "cyan"))
    stats = mgr.stats()
    now_t = time.time()
    if now_t - state.last_speed_sample >= 0.4:
        state.speed_samples.append(float(stats.get("downloading_bytes_per_sec") or 0.0))
        del state.speed_samples[:-16]
        state.last_speed_sample = now_t
    spark = _sparkline(state.speed_samples) if (
        len(state.speed_samples) >= 2 and any(v > 0 for v in state.speed_samples)
    ) else ""

    header_panel = _build_header_panel(mgr, state, stats, theme, accent2, width, spark=spark)
    footer_bar, footer_lines = _build_footer_bar(state, mgr, accent2, width)
    deck_size = max(3, footer_lines + 2)
    hide_deck = (state.modal is not None and height <= 26)
    actual_deck = 0 if hide_deck else deck_size

    header_size = 4
    wide_split = width >= 106 and state.modal is None and not state.show_help and state.view != "settings"
    pane_width = max(54, (width * 2) // 3) if wide_split else width
    visible_rows = max(4, height - header_size - actual_deck - (9 if width >= 106 else 10))

    if state.modal is not None:
        modal_w = min(width - 2, max(76, int(width * 0.84))) if width >= 92 else width
        modal_panel = render_modal_rich(
            state.modal, theme=theme, accent2=accent2, width=modal_w,
            max_height=max(12, height - header_size - actual_deck),
        )
        middle_renderable = Align.center(modal_panel, vertical="middle") if Align is not None else modal_panel
    elif state.show_help:
        help_tbl = Table(expand=True, border_style=theme, show_header=False, box=box.SIMPLE, padding=(0, 2))
        help_tbl.add_column("Key / Input", style=f"bold {accent2}", width=20)
        help_tbl.add_column("Action Description")
        for k, desc in [
            ("m / F2", "Open interactive Action Menu (all commands)"),
            (": / Ctrl+K", "Command Palette — search every action, job and view"),
            ("Mouse Click / Wheel", "Click tabs, filters, rows, inspector buttons, settings controls & modal buttons"),
            ("Right Click row", "Job context menu (details, pause, edit, retry, cancel, delete)"),
            ("↑/↓ or j/k", "Navigate rows (PgUp / PgDn / Home / End / Wheel scroll)"),
            ("Space / Enter", "Pause/Resume or Toggle  |  Open Job Details + Checksum Verify"),
            ("a / e / d / c / R", "Add (URLs / Batch / Sequential) / Edit / Delete (Keep or Purge) / Cancel / Retry"),
            ("f", "Choose Download Save Folder (1-click ~/Downloads, Desktop, browse or custom)"),
            ("v / V / A", "Toggle mark / Visual range select (↑/↓ extends) / Select or clear all filtered jobs"),
            ("s / +/-", "Toggle Sequential (1-by-1) mode / Adjust global max concurrent"),
            ("i / I", "Cycle Inspector tab / focus Inspector ([ ] switch tab, Esc back)"),
            ("H", "Collapse or expand the view tab bar"),
            ("T", "Collapse or expand the Downloads filter bar"),
            ("Ctrl+V", "Paste clipboard into the focused modal text field"),
            ("p / r / x", "Pause all / Resume all / Cancel all"),
            ("/ / o / 1..6", "Live search / Cycle sort order / Filter by status"),
            ("Tab / [ / ]", "Switch tabs: Downloads · Queues · Schedules · Events · Settings"),
            ("q / Esc", "Quit OpenDL / Close active modal or overlay"),
        ]:
            help_tbl.add_row(k, desc)
        middle_renderable = Panel(
            Group(help_tbl, Text(""), Align.center(_ui_btn("Close Help [?]", ("key", "?"), variant="accent", accent=accent2))),
            title=f"[bold {accent2}]Keyboard & Mouse Control Guide[/]",
            border_style=accent2, box=box.ROUNDED, padding=(1, 2),
        )
    elif state.view == "queues":
        qs = mgr.list_queues() if hasattr(mgr, "list_queues") else []
        _clamp_scroll(state, len(qs), visible_rows)
        tbar = Text.assemble(
            _ui_btn("+ New Queue [n]", ("key", "n"), variant="primary", accent=accent2), ("  ·  ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), ("  ·  ", "grey35"),
            _ui_btn("Toggle Seq [s]", ("key", "s"), variant="link", accent=accent2),
        )
        qt = Table(expand=True, header_style=f"bold {theme}", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
        qt.add_column("", width=2, no_wrap=True)
        qt.add_column("Queue", min_width=12)
        qt.add_column("Conc", justify="right", width=11)
        qt.add_column("Priority", justify="right", width=8)
        qt.add_column("Speed Limit", justify="right", width=12)
        qt.add_column("Default Dir")
        for idx, q in enumerate(qs[state.scroll_offset:state.scroll_offset + visible_rows], start=state.scroll_offset):
            sel = idx == state.selected_idx
            qd = q if isinstance(q, dict) else q.__dict__
            conc = int(qd.get("concurrency", 4))
            sl = int(qd.get("speed_limit", 0))
            hit_q = ("row", idx)
            qt.add_row(
                Text("▶" if sel else " ", style=hit_style(f"bold {accent2}", hit_q)),
                Text(str(qd.get("name", "")), style=hit_style("bold white" if sel else "", hit_q)),
                Text(f"{conc}{' [SEQ]' if conc == 1 else ''}", style=hit_style("yellow" if conc == 1 else "white", ("queue_conc_toggle", idx))),
                Text(str(qd.get("priority", 0)), style=hit_style("", hit_q)),
                Text(_human(sl) + "/s" if sl else "unlimited", style=hit_style("", hit_q)),
                Text(str(qd.get("default_dir") or "-"), style=hit_style("dim", hit_q)),
            )
        middle_renderable = Panel(Group(tbar, qt), title=f"[bold {theme}]Queues & Concurrency ({len(qs)})[/]", border_style=theme, box=box.ROUNDED, padding=(0, 1))
    elif state.view == "schedules":
        ss = mgr.list_schedules() if hasattr(mgr, "list_schedules") else []
        _clamp_scroll(state, len(ss), visible_rows)
        tbar = Text.assemble(
            _ui_btn("+ New Schedule [n]", ("key", "n"), variant="primary", accent=accent2), ("  ·  ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), ("  ·  ", "grey35"),
            _ui_btn("On/Off [Space]", ("key", " "), variant="link", accent=accent2),
        )
        st_tbl = Table(expand=True, header_style=f"bold {theme}", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
        st_tbl.add_column("", width=2, no_wrap=True)
        st_tbl.add_column("ID", width=9, no_wrap=True)
        st_tbl.add_column("Kind", width=9)
        st_tbl.add_column("At / Int", width=13)
        st_tbl.add_column("Window", width=11)
        st_tbl.add_column("Target / URL", min_width=14)
        st_tbl.add_column("TZ", width=8)
        show_next = width >= 100
        if show_next:
            st_tbl.add_column("Next", width=13, no_wrap=True)
        st_tbl.add_column("On", width=7)
        for idx, s in enumerate(ss[state.scroll_offset:state.scroll_offset + visible_rows], start=state.scroll_offset):
            sel = idx == state.selected_idx
            sd = s if isinstance(s, dict) else s.to_dict()
            at_v = sd.get("at") or (f"{sd.get('interval_seconds')}s" if sd.get("interval_seconds") else "-")
            win = f"{sd['start']}-{sd['stop']}" if (sd.get("start") and sd.get("stop")) else "-"
            en = bool(sd.get("enabled", True))
            hit_s = ("row", idx)
            st_tbl.add_row(
                Text("▶" if sel else " ", style=hit_style(f"bold {accent2}", hit_s)),
                Text(str(sd.get("id", ""))[:8], style=hit_style("bold white" if sel else "", hit_s)),
                Text(str(sd.get("kind", "")), style=hit_style("", hit_s)),
                Text(str(at_v), style=hit_style("", hit_s)),
                Text(win, style=hit_style("", hit_s)),
                Text(str(sd.get("url") or sd.get("target") or "-"), style=hit_style("", hit_s)),
                Text(str(sd.get("tz", "UTC")), style=hit_style("", hit_s)),
                *([Text(_next_fire_label(s), style=hit_style("dim", hit_s))] if show_next else []),
                pill(" YES " if en else " NO  ", ("sched_toggle", idx), style="bold #0d1117 on #3fb950" if en else "bold #ffffff on #da3633"),
            )
        if not ss:
            st_tbl.add_row("", "—", "", "", "", pill("no schedules — click [n] New Schedule", ("key", "n"), style="dim"), "", *([""] if show_next else []), "")
        middle_renderable = Panel(Group(tbar, st_tbl), title=f"[bold {theme}]Automated Schedules ({len(ss)})[/]", border_style=theme, box=box.ROUNDED, padding=(0, 1))
    elif state.view == "events":
        evs = mgr.store.list_events(100) if hasattr(mgr, "store") else []
        if state.event_filter != "all":
            evs = [e for e in evs if state.event_filter in str(e.get("type", "")).lower()]
        _clamp_scroll(state, len(evs), visible_rows)
        tbar = Text.assemble(
            _ui_btn(f"Filter: {state.event_filter} [f]", ("key", "f"), variant="accent", accent=accent2), ("  ·  ", "grey35"),
            _ui_btn("Inspect JSON [Enter]", ("key", "\r"), variant="link", accent=accent2),
        )
        et = Table(expand=True, header_style=f"bold {theme}", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
        et.add_column("", width=2, no_wrap=True)
        et.add_column("Time", width=19, no_wrap=True)
        et.add_column("Event", width=18, no_wrap=True)
        et.add_column("Job", width=10, no_wrap=True)
        et.add_column("Queue", width=10)
        et.add_column("Detail")
        for idx, ev in enumerate(evs[state.scroll_offset:state.scroll_offset + visible_rows], start=state.scroll_offset):
            sel = idx == state.selected_idx
            ts = ev.get("time")
            ts_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if isinstance(ts, (int, float)) else str(ts or "")
            raw_d = str(ev.get("data") or "")
            hit_e = ("row", idx)
            et.add_row(
                Text("▶" if sel else " ", style=hit_style(f"bold {accent2}", hit_e)),
                Text(ts_s, style=hit_style("bold white" if sel else "", hit_e)),
                Text(str(ev.get("type", "")), style=hit_style("bold white" if sel else "", hit_e)),
                Text(str(ev.get("job_id") or "-")[:8], style=hit_style("", hit_e)),
                Text(str(ev.get("queue") or "-"), style=hit_style("", hit_e)),
                Text(raw_d[:36], style=hit_style("dim", hit_e)),
            )
        middle_renderable = Panel(Group(tbar, et), title=f"[bold {theme}]Activity Log ({len(evs)})[/]", border_style=theme, box=box.ROUNDED, padding=(0, 1))
    elif state.view == "settings":
        srows = _settings_rows(mgr, state, cfg)
        _clamp_scroll(state, len(srows), visible_rows)
        stbl = Table(expand=True, header_style=f"bold {theme}", box=box.SIMPLE, padding=(0, 2), collapse_padding=True)
        stbl.add_column("", width=2, no_wrap=True)
        stbl.add_column("Setting", width=26, style="bold")
        stbl.add_column("Value", ratio=1)
        stbl.add_column("Controls", width=15, justify="right", no_wrap=True)
        for idx, r in enumerate(srows):
            sel = idx == state.selected_idx
            hit_r = ("row", idx)
            if r["kind"] in ("num", "cycle"):
                ctrl = Text.assemble(
                    ("[  ", "grey42"),
                    (" < ", hit_style(f"bold {accent2}", ("setting_delta", idx, -1))),
                    ("│", "grey35"),
                    (" > ", hit_style(f"bold {accent2}", ("setting_delta", idx, 1))),
                    ("  ]", "grey42"),
                )
            elif r["kind"] == "toggle":
                act = ("setting_act", idx)
                ctrl = Text.assemble(
                    ("[  ", hit_style("grey42", act)),
                    ("Toggle", hit_style("bold #3fb950" if sel else "grey85", act)),
                    ("   ]", hit_style("grey42", act)),
                )
            elif r["key"] == "web_server":
                act = ("setting_act", idx)
                lbl_b = "Stop Web " if state.web_server else "Start Web"
                c_st = "bold #ff7b72" if state.web_server else "bold #3fb950"
                ctrl = Text.assemble(
                    ("[ ", hit_style("grey42", act)),
                    (lbl_b, hit_style(c_st, act)),
                    (" ]", hit_style("grey42", act)),
                )
            elif r["kind"] == "action":
                act = ("setting_act", idx)
                ctrl = Text.assemble(
                    ("[   ", hit_style("grey42", act)),
                    ("Run…", hit_style("grey85", act)),
                    ("    ]", hit_style("grey42", act)),
                )
            else:
                act = ("setting_act", idx)
                ctrl = Text.assemble(
                    ("[   ", hit_style("grey42", act)),
                    ("Edit…", hit_style(f"bold {accent2}" if sel else accent2, act)),
                    ("   ]", hit_style("grey42", act)),
                )
            stbl.add_row(
                Text("▶" if sel else " ", style=hit_style(f"bold {accent2}", hit_r)),
                Text(r["label"], style=hit_style("bold #f0f6fc" if sel else "grey85", hit_r)),
                Text(r["val"], style=hit_style(f"bold {accent2}" if sel else "grey74", hit_r)),
                ctrl,
            )
        engines = Text(
            f"SQLite auto-save  ·  aria2c={'yes' if cfg.get('aria2c_available') else 'no'}  ·  yt-dlp={'yes' if cfg.get('ytdlp_available') else 'no'}",
            style="dim",
        )
        middle_renderable = Panel(Group(stbl, engines), title=f"[bold {theme}]Control Center Settings[/]", border_style=theme, box=box.ROUNDED, padding=(0, 2))
    else:
        # Collapsible filter / sort / search bar inside the Downloads panel
        f_pills = [pill(
            " ▾ " if not state.filters_collapsed else " ▸ ",
            ("toolbar_toggle", True), style="bold grey62",
        )]
        if state.filters_collapsed:
            q_txt = f' · search:"{state.search_query}"' if (state.search_query or state.search_mode) else ""
            f_pills.append(Text(
                f"Filters:{state.status_filter} · sort:{state.sort_by}{q_txt} · [T] expand",
                style="dim",
            ))
        else:
            for i, f in enumerate(_FILTERS, 1):
                if state.status_filter == f:
                    f_pills.append(pill(f" {i}:{f} ", ("filter", f), style=f"bold #0d1117 on {accent2}"))
                else:
                    f_pills.append(pill(f"{i}:{f}", ("filter", f), style="grey58"))
            f_pills.append(_ui_btn(f"Sort:{state.sort_by} [o]", ("key", "o"), variant="link", accent=accent2))
            if state.search_query or state.search_mode:
                cursor = "▌" if state.search_mode else ""
                f_pills.append(pill(f" /{state.search_query}{cursor} ", ("key", "/"), style="bold #0d1117 on #d29922"))
            else:
                f_pills.append(_ui_btn("Search [/]", ("key", "/"), variant="link", accent=accent2))

        fbar = Text()
        fbar_max_w = max(36, pane_width - 4)
        fbar_cur_w = 0
        for fp in f_pills:
            pw = len(fp.plain)
            sep_s = "  "
            need = pw + (len(sep_s) if fbar_cur_w > 0 else 0)
            if fbar_cur_w > 0 and fbar_cur_w + need > fbar_max_w:
                fbar.append("\n")
                fbar_cur_w = 0
            elif fbar_cur_w > 0:
                fbar.append(sep_s)
                fbar_cur_w += len(sep_s)
            fbar.append_text(fp)
            fbar_cur_w += pw

        compact = pane_width < 84
        bar_w = 5 if compact else (8 if wide_split and width < 130 else 11)
        prog_col_w = bar_w + 7
        table = Table(
            expand=True, header_style=f"bold {theme}", box=box.SIMPLE,
            padding=(0, 0) if state.density == "compact" else (0, 1),
            collapse_padding=True, pad_edge=False, show_lines=False,
        )
        table.add_column("", width=1 if compact else 2, no_wrap=True)
        table.add_column("ID", style="dim", width=6 if compact else 8, no_wrap=True)
        table.add_column("File", ratio=1, min_width=14 if compact else 18, overflow="ellipsis", no_wrap=True)
        table.add_column("Status", width=10 if compact else 11, no_wrap=True)
        table.add_column("Progress", width=prog_col_w, no_wrap=True)
        show_speed = "speed" in state.columns
        show_size = "size" in state.columns
        if show_speed:
            table.add_column("Speed", width=7 if compact else 8, justify="right", no_wrap=True)
        if show_size:
            table.add_column("Size", width=6 if compact else 7, justify="right", no_wrap=True)
        show_eta = ("eta" in state.columns) and ((width >= 132) or (not wide_split and pane_width >= 88))
        if show_eta:
            table.add_column("ETA", width=7, justify="right", no_wrap=True)
        show_queue = ("queue" in state.columns) and width >= 140
        if show_queue:
            table.add_column("Queue", width=10, no_wrap=True)

        jobs = _filtered_jobs(mgr, state)
        _clamp_scroll(state, len(jobs), visible_rows)
        if not jobs:
            table.add_row("", "—", pill("no matching downloads — click + Add [a] or Menu [m]", ("key", "a"), style="dim"),
                          "", "", *([""] if show_speed else []), *([""] if show_size else []),
                          *([""] if show_eta else []), *([""] if show_queue else []))
        else:
            window = jobs[state.scroll_offset:state.scroll_offset + visible_rows]
            for offset_i, j in enumerate(window):
                idx = state.scroll_offset + offset_i
                sel = idx == state.selected_idx
                marked = j.id in state.marked
                mark_glyph = ("✓" if marked else ("▶" if sel else " "))
                st = j.status.value
                style = _STATUS_STYLE.get(st, "white")
                icon = _STATUS_ICON.get(st, "")
                fn = j.filename or j.url or ""
                speed = f"{_human(j.speed)}/s" if j.speed else "-"
                size = _human(j.total) if j.total else "-"
                barcolor = {"failed": "red", "completed": "green", "paused": "magenta", "canceled": "grey50"}.get(st, accent2)
                row_style = "on #1c2128" if sel else ("on #141920" if marked else "")
                hit_row = ("row", idx)
                cells = [
                    Text(mark_glyph, style=hit_style("bold green" if marked else (f"bold {accent2}" if sel else ""), ("mark_row", idx))),
                    Text(j.id[:8], style=hit_style("dim", hit_row)),
                    Text(fn, style=hit_style("bold" if sel else "", hit_row)),
                    Text(f"{icon} {st}", style=hit_style(style, hit_row)),
                    _bar(j.progress, width=bar_w, color=barcolor),
                ]
                if show_speed:
                    cells.append(Text(speed, style=hit_style("", hit_row)))
                if show_size:
                    cells.append(Text(size, style=hit_style("", hit_row)))
                if show_eta:
                    cells.append(Text(_eta_of(j), style=hit_style("", hit_row)))
                if show_queue:
                    cells.append(Text(str(j.queue), style=hit_style("dim", hit_row)))
                table.add_row(*cells, style=row_style)

        dl_items = [fbar, table]
        if jobs and not wide_split:
            sj = jobs[state.selected_idx]
            range_lbl = f" [{state.scroll_offset + 1}-{min(len(jobs), state.scroll_offset + visible_rows)}/{len(jobs)}]" if len(jobs) > visible_rows else ""
            mark_lbl = f" · marked={len(state.marked)}" if state.marked else ""
            dl_items.append(Text.assemble(
                (f"[{sj.id[:8]}] ", "bold dim"), (f"q={sj.queue} bk={sj.backend}", "dim"),
                (range_lbl + mark_lbl + "  ", f"bold {accent2}"),
                (sj.url[:max(20, pane_width - 42)], accent2),
            ))
        range_title = f" ({state.scroll_offset + 1}-{min(len(jobs), state.scroll_offset + visible_rows)}/{len(jobs)})" if jobs else ""
        middle_renderable = Panel(
            Group(*dl_items),
            title=f"[bold {theme}]Downloads{range_title}[/]",
            border_style=theme, box=box.ROUNDED, padding=(0, 1),
        )

    root = Layout()
    sections = [Layout(header_panel, name="header", size=header_size)]
    if wide_split:
        mid = Layout(name="workspace", ratio=1)
        mid.split_row(
            Layout(middle_renderable, name="main", ratio=2),
            Layout(_build_inspector_panel(mgr, state, theme, accent2, width), name="inspector", ratio=1, minimum_size=36),
        )
        sections.append(mid)
    else:
        sections.append(Layout(middle_renderable, name="workspace", ratio=1))

    if not hide_deck:
        deck_title = f"[bold {accent2}]▸ {state.toast}[/]" if (state.toast and time.time() < state.toast_until) else "[grey54]Quick Actions[/]"
        deck_panel = Panel(footer_bar, title=deck_title, border_style="grey35", box=box.ROUNDED, padding=(0, 1))
        sections.append(Layout(deck_panel, name="footer", size=deck_size))

    root.split_column(*sections)
    _update_hitboxes(root, state, width=width, height=height)
    return root


def render_rich(mgr):
    if not _HAS_RICH:
        print(render_once(mgr))
        return
    console = Console()
    console.print(build_rich_renderable(mgr, term_width=console.width, term_height=console.height))


def search_jobs(mgr, query: str) -> list:
    q = (query or "").lower()
    return [j for j in mgr.list() if q in (j.filename or "").lower() or q in (j.url or "").lower() or q in j.id]


def format_search(mgr, query: str) -> str:
    js = search_jobs(mgr, query)
    return "\n".join(f"{j.id}  {j.status.value:<10} {j.filename or j.url}" for j in js) or "(no matches)"


def prompt_search(mgr) -> None:
    try:
        query = input("\nsearch: ").strip()
    except (EOFError, KeyboardInterrupt):
        return
    if not query:
        return
    print(format_search(mgr, query))
    print("\npress Enter to continue")
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass


# ---------------- modal builders & executors ----------------

def _open_action_menu(mgr, state: _TuiState) -> ModalState:
    items = [
        {"cat": "Add", "label": "Add Download / Batch URLs", "cmd": "open_add", "hint": "a"},
        {"cat": "Mode", "label": f"Toggle Sequential 1-by-1 (now conc={mgr.max_concurrent})", "cmd": "toggle_seq", "hint": "s"},
        {"cat": "Job", "label": "Pause / Resume Selected", "cmd": "job_toggle", "hint": "Space"},
        {"cat": "Job", "label": "Edit Selected Job (URL/Queue/Limit/Priority)", "cmd": "open_edit_job", "hint": "e"},
        {"cat": "Job", "label": "Job Details & Verify Checksum", "cmd": "open_detail", "hint": "Enter"},
        {"cat": "Job", "label": "Retry / Refresh Selected", "cmd": "job_retry", "hint": "R"},
        {"cat": "Job", "label": "Delete Selected / Marked (Keep or Purge)", "cmd": "open_delete", "hint": "d"},
        {"cat": "Batch", "label": "Pause All Active/Queued", "cmd": "pause_all", "hint": "p"},
        {"cat": "Batch", "label": "Resume All Paused/Failed", "cmd": "resume_all", "hint": "r"},
        {"cat": "Batch", "label": "Cancel All Active/Queued", "cmd": "cancel_all", "hint": "x"},
        {"cat": "Batch", "label": "Clear Completed/Failed/Canceled Records", "cmd": "open_purge_done", "hint": ""},
        {"cat": "Queue", "label": "New Queue (Custom Concurrency & Speed)", "cmd": "open_new_queue", "hint": "Tab→n"},
        {"cat": "Sched", "label": "New Schedule (at/daily/weekly/interval)", "cmd": "open_new_sched", "hint": "Tab→n"},
        {"cat": "Config", "label": f"Save Folder ({_short_dir(str(_mgr_config(mgr).get('download_dir', '.')), 24)})", "cmd": "open_folder_picker", "hint": "f"},
        {"cat": "Config", "label": "Open Settings Tab (Limits, Theme, Domains)", "cmd": "goto_settings", "hint": "Tab"},
        {"cat": "Config", "label": "Command Palette (search every action, job, view)", "cmd": "open_palette", "hint": ":"},
    ]
    return ModalState(kind="menu", action_id="action_menu", title="OpenDL Action Menu", items=items)


def _open_job_menu(job) -> ModalState:
    """Row-scoped context menu (right click on a download row)."""
    return ModalState(
        kind="menu", action_id="job_menu",
        title=f"Job Menu · {job.id[:8]}",
        subtitle=job.filename or job.url or "",
        items=[
            {"cat": "Job", "label": "Details / Verify Checksum", "cmd": "open_detail", "hint": "Enter"},
            {"cat": "Job", "label": "Pause / Resume", "cmd": "job_toggle", "hint": "Space"},
            {"cat": "Job", "label": "Edit (URL/Queue/Limit/Priority)", "cmd": "open_edit_job", "hint": "e"},
            {"cat": "Job", "label": "Retry / Refresh", "cmd": "job_retry", "hint": "R"},
            {"cat": "Job", "label": "Cancel (keep partial file)", "cmd": "job_cancel", "hint": "c"},
            {"cat": "Job", "label": "Delete (Keep or Purge)", "cmd": "open_delete", "hint": "d"},
        ],
    )


def _open_palette(mgr, state: _TuiState) -> ModalState:
    """Searchable command palette over actions, views and jobs (the ':' / Ctrl+K entry)."""
    items = [{"cat": "Action", **it} for it in _open_action_menu(mgr, state).items]
    for v in _VIEWS:
        items.append({"cat": "View", "label": f"Go to {v.upper()}", "cmd": "goto_view", "hint": "", "view": v})
    for j in mgr.list()[:20]:
        items.append({
            "cat": "Job",
            "label": f"{j.filename or j.url or j.id}  [{j.status.value}]",
            "cmd": "open_job", "hint": j.id[:8], "job_id": j.id,
        })
    return ModalState(kind="palette", action_id="palette_run", title="Command Palette", items=items,
                      payload={"query": ""})


def _open_folder_picker_modal(mgr, browse_dir: Optional[str] = None) -> ModalState:
    cfg = _mgr_config(mgr)
    cur_dl = str(cfg.get("download_dir", ".") or ".")
    bdir, dir_items = _list_dir_entries(browse_dir or cur_dl)
    return ModalState(
        kind="dir_picker",
        action_id="submit_download_dir",
        title="Download Storage Location",
        subtitle="Click a Quick Preset to apply right away, browse folders, or edit path.",
        fields=[
            FormField("value", "Save Downloads To", "text", cur_dl, placeholder="e.g. ~/Downloads"),
            FormField("auto_categorize", "Auto-Sort Subfolders", "toggle", bool(cfg.get("auto_categorize", True))),
        ],
        items=dir_items,
        payload={"presets": _preset_download_dirs(), "browse_dir": bdir, "browse_idx": 0},
    )


def _open_add_modal(mgr, state: _TuiState) -> ModalState:
    cfg = _mgr_config(mgr)
    qnames = [q["name"] if isinstance(q, dict) else q.name for q in mgr.list_queues()] or ["default"]
    return ModalState(
        kind="form", action_id="submit_add", title="Add Download(s) or Batch",
        subtitle="Enter one or multiple space/comma-separated URLs, or a .txt batch file path.",
        fields=[
            FormField("urls", "URL(s)", "text", "", placeholder="https://... (space/comma separated)"),
            FormField("batch_file", "Batch File (.txt)", "text", "", placeholder="optional path/to/urls.txt"),
            FormField("sequential", "Sequential (1-by-1)", "toggle", mgr.max_concurrent == 1),
            FormField("queue", "Queue", "cycle", "default", options=qnames),
            FormField("output", "Output Dir", "text", "", placeholder=f"blank = {_short_dir(str(cfg.get('download_dir', '.')), 24)}"),
            FormField("filename", "Filename (1 URL)", "text", "", placeholder="optional override"),
            FormField("backend", "Backend", "cycle", cfg.get("backend", "auto"), options=_BACKENDS),
            FormField("connections", "Connections", "text", str(cfg.get("default_connections", 4))),
            FormField("speed_limit", "Speed Limit", "text", "0", placeholder="0, 500K, 2M"),
            FormField("priority", "Priority", "text", "0"),
            FormField("checksum", "Checksum", "text", "", placeholder="optional expected hash"),
            FormField("checksum_type", "Checksum Type", "cycle", "sha256", options=_CSUM_TYPES),
            FormField("extract", "Extract Archive", "toggle", False),
        ],
    )


def _open_edit_job_modal(mgr, job) -> ModalState:
    qnames = [q["name"] if isinstance(q, dict) else q.name for q in mgr.list_queues()] or ["default"]
    if job.queue not in qnames:
        qnames.append(job.queue)
    return ModalState(
        kind="form", action_id="submit_edit_job", title=f"Edit Job {job.id[:8]}",
        payload={"job_id": job.id},
        fields=[
            FormField("url", "URL", "text", job.url),
            FormField("queue", "Queue", "cycle", job.queue, options=qnames),
            FormField("priority", "Priority", "text", str(getattr(job, "priority", 0))),
            FormField("connections", "Connections", "text", str(getattr(job, "connections", 4))),
            FormField("speed_limit", "Speed Limit", "text", _human(getattr(job, "speed_limit", 0)) if getattr(job, "speed_limit", 0) else "0"),
            FormField("backend", "Backend", "cycle", getattr(job, "backend", "auto"), options=_BACKENDS),
            FormField("category", "Category", "text", str(getattr(job, "category", "") or "")),
        ],
    )


def _open_job_detail_modal(job, checksum_info: Optional[dict] = None) -> ModalState:
    rows = [
        ("ID", job.id),
        ("Filename", job.filename or "-"),
        ("Status", job.status.value),
        ("URL", job.url),
        ("Dest", job.dest or "-"),
        ("Queue / Prio", f"{job.queue} / {getattr(job, 'priority', 0)}"),
        ("Backend / Proto", f"{job.backend} / {job.protocol}"),
        ("Category", job.category or "-"),
        ("Progress", f"{_human(job.downloaded)} / {_human(job.total) if job.total else '?'} ({job.progress:.1f}%)"),
        ("Speed / ETA", f"{_human(job.speed)}/s · ETA {_eta_of(job)}" if job.speed else "-"),
        ("Speed Limit", _human(getattr(job, "speed_limit", 0)) + "/s" if getattr(job, "speed_limit", 0) else "unlimited"),
        ("Checksum", f"{getattr(job, 'checksum_type', 'sha256')}: {getattr(job, 'checksum', None) or '-'}"),
        ("Error", job.error or "-"),
    ]
    if checksum_info:
        if checksum_info.get("ok"):
            m = checksum_info.get("matched")
            tag = "MATCH" if m is True else ("MISMATCH" if m is False else "computed")
            rows.append(("Computed Hash", f"{checksum_info['checksum_type']}: {checksum_info['checksum']} ({tag})"))
        else:
            rows.append(("Computed Hash", f"error: {checksum_info.get('error')}"))
    return ModalState(
        kind="detail", action_id="job_detail", title=f"Job Details · {job.id[:8]}",
        payload={"job_id": job.id, "rows": rows},
        items=[
            {"label": "Verify Hash", "hotkey": "v", "cmd": "verify_checksum"},
            {"label": "Edit", "hotkey": "e", "cmd": "open_edit_job"},
            {"label": "Pause/Res", "hotkey": " ", "cmd": "job_toggle"},
            {"label": "Delete", "hotkey": "d", "cmd": "open_delete"},
        ],
    )


def _open_table_options(state: _TuiState) -> ModalState:
    def mark(on: bool) -> str:
        return "ON " if on else "OFF"

    return ModalState(
        kind="menu", action_id="table_options", title="Table Columns & Density",
        items=[
            {"cat": "Column", "label": f"Size column: {mark('size' in state.columns)}", "cmd": "toggle_column", "column": "size"},
            {"cat": "Column", "label": f"Speed column: {mark('speed' in state.columns)}", "cmd": "toggle_column", "column": "speed"},
            {"cat": "Column", "label": f"ETA column: {mark('eta' in state.columns)}", "cmd": "toggle_column", "column": "eta"},
            {"cat": "Column", "label": f"Queue column (wide): {mark('queue' in state.columns)}", "cmd": "toggle_column", "column": "queue"},
            {"cat": "Layout", "label": f"Density: {state.density} (toggle)", "cmd": "toggle_density"},
            {"cat": "Layout", "label": f"Header tabs: {'collapsed' if state.header_collapsed else 'expanded'} (toggle)", "cmd": "toggle_header", "hint": "H"},
        ],
    )


def _open_queue_modal(q=None) -> ModalState:
    qd = (q if isinstance(q, dict) else q.__dict__) if q else {}
    is_edit = bool(qd.get("name"))
    return ModalState(
        kind="form", action_id="submit_queue",
        title=f"Edit Queue: {qd['name']}" if is_edit else "New Queue",
        fields=[
            FormField("name", "Queue Name", "readonly" if is_edit else "text", qd.get("name", ""), placeholder="e.g. seq or nightly"),
            FormField("concurrency", "Concurrency", "text", str(qd.get("concurrency", 1 if not is_edit else 4))),
            FormField("priority", "Priority", "text", str(qd.get("priority", 0))),
            FormField("speed_limit", "Speed Limit", "text", _human(qd["speed_limit"]) if qd.get("speed_limit") else "0", placeholder="0, 500K, 2M"),
            FormField("default_dir", "Default Dir", "text", qd.get("default_dir") or "", placeholder="optional"),
            FormField("on_success", "On Success Hook", "text", qd.get("on_success") or "", placeholder="optional shell command"),
            FormField("on_stop", "On Stop Hook", "text", qd.get("on_stop") or "", placeholder="optional shell command"),
        ],
    )


def _open_schedule_modal(mgr, s=None) -> ModalState:
    sd = (s if isinstance(s, dict) else s.to_dict()) if s else {}
    qnames = [q["name"] if isinstance(q, dict) else q.name for q in mgr.list_queues()] or ["default"]
    return ModalState(
        kind="form", action_id="submit_schedule",
        title=f"Edit Schedule {sd.get('id', '')[:8]}" if sd.get("id") else "New Schedule",
        payload={"schedule_id": sd.get("id")},
        fields=[
            FormField("kind", "Kind", "cycle", sd.get("kind", "daily"), options=["at", "daily", "weekly", "interval"]),
            FormField("at", "At (HH:MM or ISO)", "text", sd.get("at") or "", placeholder="02:00 or 2026-12-01T02:00"),
            FormField("interval_seconds", "Interval (sec)", "text", str(sd.get("interval_seconds", 0))),
            FormField("days", "Days (0=Mon..6)", "text", ",".join(str(x) for x in (sd.get("days") or [])), placeholder="e.g. 0,2,4"),
            FormField("start", "Window Start", "text", sd.get("start") or "", placeholder="HH:MM e.g. 22:00"),
            FormField("stop", "Window Stop", "text", sd.get("stop") or "", placeholder="HH:MM e.g. 06:00"),
            FormField("tz", "Timezone", "text", sd.get("tz") or "local"),
            FormField("url", "URL (or blank)", "text", sd.get("url") or "", placeholder="blank resumes target"),
            FormField("target", "Target Queue/ID", "text", sd.get("target") or "default"),
            FormField("queue", "Queue", "cycle", sd.get("queue", "default") if sd.get("queue", "default") in qnames else qnames[0], options=qnames),
            FormField("enabled", "Enabled", "toggle", bool(sd.get("enabled", True))),
        ],
    )


def _toggle_seq_mode(mgr, state: _TuiState) -> None:
    if mgr.max_concurrent > 1:
        state.prev_conc = mgr.max_concurrent
        if hasattr(mgr, "set_concurrency"):
            mgr.set_concurrency(1)
        else:
            mgr.max_concurrent = 1
        state.notify("Sequential mode ON (1-by-1, conc=1)")
    else:
        target = max(2, state.prev_conc or 4)
        if hasattr(mgr, "set_concurrency"):
            mgr.set_concurrency(target)
        else:
            mgr.max_concurrent = target
        state.notify(f"Parallel mode ON (conc={mgr.max_concurrent})")


def _start_stop_local_web(mgr, state: _TuiState) -> None:
    if state.web_server is not None:
        try:
            state.web_server.shutdown()
            state.web_server.server_close()
        except Exception:
            pass
        try:
            from ..web.daemon import remove_daemon_info
            if getattr(mgr, "db_path", None):
                remove_daemon_info(mgr.db_path, only_pid=os.getpid())
        except Exception:
            pass
        state.web_server = None
        state.web_url = None
        state.notify("Web Dashboard stopped")
        return
    try:
        from ..web.daemon import _ReuseThreadingHTTPServer, _make_handler, ensure_token, write_daemon_info
        tok = ensure_token(mgr)
        httpd = _ReuseThreadingHTTPServer(("127.0.0.1", 0), _make_handler(mgr, tok))
        port = httpd.server_address[1]
        if getattr(mgr, "db_path", None):
            write_daemon_info(mgr, "127.0.0.1", port, "http")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        state.web_server = httpd
        state.web_url = f"http://127.0.0.1:{port}/?token={tok}"
        state.notify(f"Web Dashboard running: http://127.0.0.1:{port}/ (token in opendl.token)", ttl=8.0)
    except Exception as e:
        state.notify(f"Could not start Web Dashboard: {e}")


def _execute_command(mgr, state: _TuiState, cmd: str, data: dict) -> None:
    jobs = _filtered_jobs(mgr, state)
    sel_job = jobs[state.selected_idx] if (jobs and 0 <= state.selected_idx < len(jobs)) else None

    if cmd == "open_add":
        state.modal = _open_add_modal(mgr, state)
    elif cmd == "open_palette":
        state.modal = _open_palette(mgr, state)
    elif cmd == "goto_view":
        state.view = data.get("view") or "downloads"
        state.selected_idx = 0
        state.scroll_offset = 0
    elif cmd == "open_job":
        j = mgr.get(data.get("job_id")) if data.get("job_id") else None
        if j is not None:
            state.modal = _open_job_detail_modal(j)
    elif cmd == "toggle_seq":
        _toggle_seq_mode(mgr, state)
    elif cmd == "job_toggle" and sel_job is not None:
        if sel_job.status in (Status.ACTIVE, Status.QUEUED):
            mgr.pause(sel_job.id)
            state.notify(f"paused {sel_job.filename or sel_job.id}")
        elif sel_job.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
            mgr.resume(sel_job.id)
            state.notify(f"resumed {sel_job.filename or sel_job.id}")
    elif cmd == "open_edit_job":
        target = mgr.get(data.get("job_id")) if data.get("job_id") else sel_job
        if target is not None:
            state.modal = _open_edit_job_modal(mgr, target)
    elif cmd == "open_detail" and sel_job is not None:
        state.modal = _open_job_detail_modal(sel_job)
    elif cmd == "verify_checksum":
        jid = data.get("job_id") or (sel_job.id if sel_job else None)
        if jid and hasattr(mgr, "verify_job_checksum"):
            res = mgr.verify_job_checksum(jid)
            j = mgr.get(jid) or sel_job
            if j:
                state.modal = _open_job_detail_modal(j, checksum_info=res)
    elif cmd == "job_retry" and sel_job is not None:
        mgr.refresh(sel_job.id)
        state.notify(f"requeued {sel_job.filename or sel_job.id}")
    elif cmd == "job_cancel" and sel_job is not None:
        mgr.cancel(sel_job.id)
        state.notify(f"canceled {sel_job.filename or sel_job.id}")
    elif cmd == "open_delete":
        ids = sorted(state.marked) if state.marked else ([data.get("job_id") or (sel_job.id if sel_job else "")] if (data.get("job_id") or sel_job) else [])
        ids = [i for i in ids if i]
        if ids:
            state.modal = ModalState(
                kind="confirm", action_id="confirm_delete", title="Delete Download(s)",
                payload={"ids": ids, "message": f"Delete {len(ids)} job(s)? Choose whether to keep or erase files on disk."},
                items=[
                    {"label": "Keep File(s)", "cmd": "do_delete_keep", "color": "yellow"},
                    {"label": "Purge File(s)", "cmd": "do_delete_purge", "color": "red"},
                    {"label": "Cancel", "cmd": "noop", "color": "grey50"},
                ],
            )
    elif cmd in ("do_delete_keep", "do_delete_purge"):
        purge = cmd == "do_delete_purge"
        for jid in data.get("ids", []):
            mgr.remove(jid, purge=purge)
            state.marked.discard(jid)
        state.notify(f"removed {len(data.get('ids', []))} job(s){' + purged files' if purge else ''}")
    elif cmd == "pause_all":
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED):
                mgr.pause(j.id)
        state.notify("paused all active/queued jobs")
    elif cmd == "resume_all":
        for j in mgr.list():
            if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                mgr.resume(j.id)
        state.notify("resumed jobs")
    elif cmd == "cancel_all":
        for j in mgr.list():
            if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED):
                mgr.cancel(j.id)
        state.notify("canceled active/queued/paused jobs")
    elif cmd == "open_purge_done":
        state.modal = ModalState(
            kind="confirm", action_id="confirm_purge_done", title="Clear Finished Jobs",
            payload={"message": "Clear all completed, failed, and canceled entries from the list?"},
            items=[
                {"label": "Clear Records Only", "cmd": "do_purge_done_keep", "color": "yellow"},
                {"label": "Clear + Delete Files", "cmd": "do_purge_done_files", "color": "red"},
                {"label": "Cancel", "cmd": "noop", "color": "grey50"},
            ],
        )
    elif cmd in ("do_purge_done_keep", "do_purge_done_files"):
        cnt = mgr.purge_completed(remove_files=(cmd == "do_purge_done_files")) if hasattr(mgr, "purge_completed") else 0
        state.notify(f"cleared {cnt} finished job(s)")
    elif cmd == "toggle_column":
        col = str(data.get("column") or "")
        if col:
            if col in state.columns:
                state.columns.discard(col)
            else:
                state.columns.add(col)
        state.modal = _open_table_options(state)
    elif cmd == "toggle_density":
        state.density = "compact" if state.density == "comfortable" else "comfortable"
        state.modal = _open_table_options(state)
    elif cmd == "toggle_header":
        state.header_collapsed = not state.header_collapsed
        state.modal = _open_table_options(state)
    elif cmd == "open_new_queue":
        state.modal = _open_queue_modal(None)
    elif cmd == "open_new_sched":
        state.modal = _open_schedule_modal(mgr, None)
    elif cmd == "open_folder_picker":
        state.modal = _open_folder_picker_modal(mgr)
    elif cmd == "goto_settings":
        state.view = "settings"
        state.selected_idx = 0
        state.scroll_offset = 0
    elif cmd == "submit_add":
        urls: list[str] = []
        raw_urls = str(data.get("urls") or "").strip()
        if raw_urls:
            for token in raw_urls.replace(",", " ").replace(";", " ").split():
                if token.strip():
                    urls.append(token.strip())
        bf = str(data.get("batch_file") or "").strip()
        if bf:
            try:
                with open(bf, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#"):
                            urls.append(line)
            except OSError as e:
                state.notify(f"batch file error: {e}")
                return
        if not urls:
            state.notify("no URL provided")
            return
        if data.get("sequential"):
            if hasattr(mgr, "set_concurrency"):
                mgr.set_concurrency(1)
            else:
                mgr.max_concurrent = 1
        sl = parse_bytes(data.get("speed_limit", 0))
        conns = max(1, int(str(data.get("connections") or "4").strip() or "4"))
        prio = int(str(data.get("priority") or "0").strip() or "0")
        meta = {"post_process": {"extract": True}} if data.get("extract") else None
        out_dir = str(data.get("output") or "").strip() or None
        fname = str(data.get("filename") or "").strip() or None
        csum = str(data.get("checksum") or "").strip() or None
        added = 0
        resumed = 0
        existing_cnt = 0
        for u in urls:
            kw = dict(
                queue=data.get("queue") or "default",
                dest_dir=out_dir,
                filename=fname if len(urls) == 1 else None,
                backend=data.get("backend") or "auto",
                connections=conns,
                speed_limit=sl,
                priority=prio,
                checksum=csum if len(urls) == 1 else None,
                checksum_type=data.get("checksum_type") or "sha256",
                meta=meta,
                on_duplicate="policy",
            )
            job = mgr.add(u, **kw)
            act = getattr(job, "_duplicate_action", "queued")
            if act == "resumed":
                resumed += 1
            elif getattr(job, "_duplicate", False):
                existing_cnt += 1
            else:
                added += 1
        parts = []
        if added:
            parts.append(f"queued {added}")
        if resumed:
            parts.append(f"resumed {resumed}")
        if existing_cnt:
            parts.append(f"existing {existing_cnt}")
        summary = ", ".join(parts) or "processed 0"
        state.notify(f"{summary} download(s){' [Sequential 1-by-1]' if data.get('sequential') else ''}")
    elif cmd == "submit_edit_job":
        jid = data.get("job_id")
        if jid and hasattr(mgr, "update_job"):
            mgr.update_job(
                jid,
                url=str(data.get("url") or "").strip() or None,
                queue=data.get("queue"),
                priority=int(str(data.get("priority") or "0").strip() or "0"),
                connections=max(1, int(str(data.get("connections") or "4").strip() or "4")),
                speed_limit=parse_bytes(data.get("speed_limit", 0)),
                backend=data.get("backend"),
                category=str(data.get("category") or ""),
            )
            state.notify(f"updated job {jid[:8]}")
    elif cmd == "submit_queue":
        name = str(data.get("name") or "").strip()
        if name:
            mgr.add_queue(Queue(
                name=name,
                concurrency=max(1, int(str(data.get("concurrency") or "4").strip() or "4")),
                priority=int(str(data.get("priority") or "0").strip() or "0"),
                speed_limit=parse_bytes(data.get("speed_limit", 0)),
                default_dir=str(data.get("default_dir") or "").strip() or None,
                on_success=str(data.get("on_success") or "").strip() or None,
                on_stop=str(data.get("on_stop") or "").strip() or None,
            ))
            state.notify(f"saved queue '{name}'")
    elif cmd == "do_delete_queue":
        qname = data.get("name")
        if qname and hasattr(mgr, "remove_queue"):
            ok = mgr.remove_queue(qname)
            state.notify(f"deleted queue '{qname}'" if ok else f"cannot delete '{qname}'")
    elif cmd == "submit_schedule":
        days = []
        raw_d = str(data.get("days") or "").strip()
        if raw_d:
            days = [int(x.strip()) for x in raw_d.split(",") if x.strip().isdigit()]
        sid = data.get("schedule_id")
        kw = dict(
            kind=data.get("kind") or "daily",
            at=str(data.get("at") or "").strip() or None,
            interval_seconds=max(0, int(str(data.get("interval_seconds") or "0").strip() or "0")),
            days=days,
            start=str(data.get("start") or "").strip() or None,
            stop=str(data.get("stop") or "").strip() or None,
            tz=str(data.get("tz") or "local").strip() or "local",
            url=str(data.get("url") or "").strip() or None,
            target=str(data.get("target") or "default").strip() or "default",
            queue=data.get("queue") or "default",
            enabled=bool(data.get("enabled", True)),
        )
        if sid:
            kw["id"] = sid
        mgr.add_schedule(Schedule(**kw))
        state.notify("saved schedule")
    elif cmd == "do_delete_schedule":
        sid = data.get("id")
        if sid and hasattr(mgr, "remove_schedule"):
            mgr.remove_schedule(sid)
            state.notify(f"removed schedule {sid[:8]}")
    elif cmd in ("submit_setting", "submit_download_dir"):
        key = "download_dir" if cmd == "submit_download_dir" else data.get("setting_key")
        val = data.get("value")
        if hasattr(mgr, "update_config"):
            if key == "speed_limit":
                mgr.update_config(speed_limit=parse_bytes(val))
                state.notify(f"global speed limit = {val}")
            elif key == "proxy_url":
                mgr.update_config(proxy_mode="custom", proxy_url=str(val or "").strip())
                state.notify(f"custom proxy = {val}")
            elif key == "download_dir":
                kw = {"download_dir": str(val or "").strip()}
                if "auto_categorize" in data:
                    kw["auto_categorize"] = bool(data["auto_categorize"])
                res = mgr.update_config(**kw)
                state.notify(f"save folder -> {res.get('download_dir', val)}")
    elif cmd == "submit_domain_limit":
        dom = str(data.get("domain") or "").strip()
        if dom and hasattr(mgr, "set_domain_limit"):
            rate = parse_bytes(data.get("rate", 0))
            mgr.set_domain_limit(dom, rate)
            state.notify(f"domain limit {dom} = {_human(rate)}/s" if rate else f"removed limit for {dom}")
    elif cmd == "submit_domain_auth":
        dom = str(data.get("domain") or "").strip()
        if dom and hasattr(mgr, "set_domain_auth"):
            mgr.set_domain_auth(
                dom,
                username=str(data.get("username") or "").strip() or None,
                password=str(data.get("password") or "") or None,
                cookie=str(data.get("cookie") or "").strip() or None,
                insecure_tls=bool(data.get("insecure_tls", False)),
                remove=bool(data.get("remove", False)),
            )
            state.notify(f"updated domain auth for {dom}")


def _handle_settings_key(mgr, state: _TuiState, key: str) -> bool:
    cfg = _mgr_config(mgr)
    rows = _settings_rows(mgr, state, cfg)
    if not rows:
        return True
    state.selected_idx = max(0, min(state.selected_idx, len(rows) - 1))
    r = rows[state.selected_idx]
    sk = r["key"]

    if key in ("UP", "k"):
        state.selected_idx = max(0, state.selected_idx - 1)
        return True
    if key in ("DOWN", "j"):
        state.selected_idx = min(len(rows) - 1, state.selected_idx + 1)
        return True
    if key in ("LEFT", "RIGHT", " ", "\r", "\n"):
        delta = -1 if key == "LEFT" else 1
        if sk == "max_concurrent":
            nxt = max(1, mgr.max_concurrent + delta)
            if hasattr(mgr, "set_concurrency"):
                mgr.set_concurrency(nxt)
            else:
                mgr.max_concurrent = nxt
            state.notify(f"max_concurrent = {mgr.max_concurrent}")
        elif sk == "sequential":
            _toggle_seq_mode(mgr, state)
        elif sk == "default_connections":
            nxt = max(1, min(32, int(cfg.get("default_connections", 4)) + delta))
            if hasattr(mgr, "update_config"):
                mgr.update_config(default_connections=nxt)
            state.notify(f"default_connections = {nxt}")
        elif sk == "backend":
            cur = str(cfg.get("backend", "auto"))
            idx = _BACKENDS.index(cur) if cur in _BACKENDS else 0
            nxt = _BACKENDS[(idx + delta) % len(_BACKENDS)]
            if hasattr(mgr, "update_config"):
                mgr.update_config(backend=nxt)
            state.notify(f"backend = {nxt}")
        elif sk == "proxy_mode":
            if key in ("\r", "\n"):
                state.modal = ModalState(
                    kind="form", action_id="submit_setting", title="Custom Proxy URL",
                    subtitle="Leave blank or use system/direct mode via Left/Right.",
                    payload={"setting_key": "proxy_url"},
                    fields=[FormField("value", "Proxy URL", "text", str(cfg.get("proxy_url") or ""), placeholder="socks5://127.0.0.1:20315 or http://127.0.0.1:8080")],
                )
            else:
                cur = str(cfg.get("proxy_mode", "system"))
                idx = _PROXY_MODES.index(cur) if cur in _PROXY_MODES else 0
                nxt = _PROXY_MODES[(idx + delta) % len(_PROXY_MODES)]
                if hasattr(mgr, "update_config"):
                    mgr.update_config(proxy_mode=nxt)
                state.notify(f"proxy_mode = {nxt}")
        elif sk == "duplicate_policy":
            cur = str(cfg.get("duplicate_policy", "smart"))
            idx = _DUP_POLICIES.index(cur) if cur in _DUP_POLICIES else 0
            nxt = _DUP_POLICIES[(idx + delta) % len(_DUP_POLICIES)]
            if hasattr(mgr, "update_config"):
                mgr.update_config(duplicate_policy=nxt)
            state.notify(f"duplicate_policy = {nxt}")
        elif sk == "auto_categorize":
            nxt = not bool(cfg.get("auto_categorize", True))
            if hasattr(mgr, "update_config"):
                mgr.update_config(auto_categorize=nxt)
            state.notify(f"auto_categorize = {'ON' if nxt else 'OFF'}")
        elif sk == "tui_theme":
            cur = str(state.theme_override or cfg.get("tui_theme", "magenta"))
            idx = _THEME_LIST.index(cur) if cur in _THEME_LIST else 0
            nxt = _THEME_LIST[(idx + delta) % len(_THEME_LIST)]
            state.theme_override = nxt
            if hasattr(mgr, "update_config"):
                mgr.update_config(tui_theme=nxt)
            state.notify(f"theme = {nxt}")
        elif sk == "interval":
            opts = [0.25, 0.5, 1.0, 2.0, 5.0]
            cur = min(opts, key=lambda x: abs(x - state.interval))
            state.interval = opts[(opts.index(cur) + delta) % len(opts)]
            state.notify(f"refresh interval = {state.interval:.2f}s")
        elif sk == "speed_limit" and key in ("\r", "\n", " "):
            cur_sl = int(cfg.get("speed_limit", 0))
            state.modal = ModalState(
                kind="form", action_id="submit_setting", title="Global Speed Limit",
                payload={"setting_key": "speed_limit"},
                fields=[FormField("value", "Bytes/sec", "text", _human(cur_sl) if cur_sl else "0", placeholder="0, 500K, 2M")],
            )
        elif sk == "download_dir" and key in ("\r", "\n", " "):
            state.modal = _open_folder_picker_modal(mgr)
        elif sk == "domain_limit" and key in ("\r", "\n", " "):
            state.modal = ModalState(
                kind="form", action_id="submit_domain_limit", title="Per-Domain Speed Limit",
                subtitle="Set rate=0 to remove a domain limit.",
                fields=[
                    FormField("domain", "Domain", "text", "", placeholder="example.com"),
                    FormField("rate", "Speed Limit", "text", "500K", placeholder="500K, 2M, 0"),
                ],
            )
        elif sk == "domain_auth" and key in ("\r", "\n", " "):
            state.modal = ModalState(
                kind="form", action_id="submit_domain_auth", title="Per-Domain Auth / TLS",
                fields=[
                    FormField("domain", "Domain", "text", "", placeholder="example.com"),
                    FormField("username", "Basic User", "text", ""),
                    FormField("password", "Basic Pass", "text", ""),
                    FormField("cookie", "Cookie Header", "text", ""),
                    FormField("insecure_tls", "Skip TLS Verify", "toggle", False),
                    FormField("remove", "Remove Rule", "toggle", False),
                ],
            )
        elif sk == "purge_done" and key in ("\r", "\n", " "):
            _execute_command(mgr, state, "open_purge_done", {})
        elif sk == "table_options" and key in ("\r", "\n", " "):
            state.modal = _open_table_options(state)
        elif sk == "web_server" and key in ("\r", "\n", " "):
            _start_stop_local_web(mgr, state)
    return True


def _handle_mouse_click(mgr, state: Optional[_TuiState], btn: int, col: int, row: int) -> bool:
    if state is None:
        return True
    if btn in (64, 65):
        if state.modal is not None and state.modal.kind == "dir_picker":
            cur = int(state.modal.payload.get("browse_idx", 0))
            step = -3 if btn == 64 else 3
            limit = max(0, len(state.modal.items) - 1)
            state.modal.payload["browse_idx"] = max(0, min(limit, cur + step))
            return True
        return handle_key(mgr, "UP" if btn == 64 else "DOWN", state)
    if btn == 2:  # right click -> row context menu
        hit_rc = _find_hitbox(state, col, row)
        if hit_rc is not None and hit_rc[0] == "row":
            state.selected_idx = hit_rc[1]
            jobs = _filtered_jobs(mgr, state)
            if 0 <= hit_rc[1] < len(jobs):
                state.modal = _open_job_menu(jobs[hit_rc[1]])
        return True
    if btn != 0:
        return True

    hit = _find_hitbox(state, col, row)

    if state.modal is not None:
        m = state.modal
        if hit is None:
            return True
        kind = hit[0]
        if kind == "modal_cancel":
            state.modal = None
        elif kind == "modal_submit":
            data = submit_modal_form(m)
            cmd = m.action_id
            state.modal = None
            try:
                _execute_command(mgr, state, cmd, data)
            except (ValueError, OSError) as e:
                state.notify(f"error: {e}")
        elif kind == "modal_menu":
            idx = hit[1]
            if 0 <= idx < len(m.items):
                it = m.items[idx]
                state.modal = None
                _execute_command(mgr, state, it.get("cmd") or "", dict(it))
        elif kind == "modal_btn":
            idx = hit[1]
            if 0 <= idx < len(m.items):
                btn_it = m.items[idx]
                data = dict(m.payload)
                state.modal = None
                _execute_command(mgr, state, btn_it.get("cmd") or "", data)
        elif kind == "modal_detail_btn":
            cmd = hit[1]
            payload = dict(m.payload)
            state.modal = None
            if cmd != "close":
                _execute_command(mgr, state, cmd, payload)
        elif kind == "modal_preset":
            idx = hit[1]
            presets = m.payload.get("presets") or []
            if 0 <= idx < len(presets):
                chosen = presets[idx]["path"]
                auto_cat = bool(m.fields[1].value) if len(m.fields) > 1 else None
                state.modal = None
                payload = {"value": chosen}
                if auto_cat is not None:
                    payload["auto_categorize"] = auto_cat
                try:
                    _execute_command(mgr, state, "submit_download_dir", payload)
                except (ValueError, OSError) as e:
                    state.notify(f"error: {e}")
        elif kind == "modal_browse_dir":
            idx = hit[1]
            if 0 <= idx < len(m.items):
                target = str(m.items[idx].get("path") or "")
                new_bdir, new_items = _list_dir_entries(target)
                m.payload["browse_dir"] = new_bdir
                m.payload["browse_idx"] = 0
                m.items = new_items
                if target and target != "__DRIVES__" and m.fields:
                    m.fields[0].value = target
                    m.focus_idx = 0
                    m.cursor_pos = len(target)
        elif kind == "modal_field":
            idx = hit[1]
            if 0 <= idx < len(m.fields):
                m.focus_idx = idx
                f = m.fields[idx]
                m.cursor_pos = len(str(f.value or "")) if f.kind == "text" else 0
                if f.kind == "toggle":
                    f.value = not bool(f.value)
                elif f.kind == "cycle" and f.options:
                    cur = f.options.index(f.value) if f.value in f.options else 0
                    f.value = f.options[(cur + 1) % len(f.options)]
        elif kind == "modal_field_delta":
            idx, delta = hit[1], hit[2]
            if 0 <= idx < len(m.fields):
                m.focus_idx = idx
                f = m.fields[idx]
                if f.kind == "cycle" and f.options:
                    cur = f.options.index(f.value) if f.value in f.options else 0
                    f.value = f.options[(cur + delta) % len(f.options)]
        return True

    if hit is not None:
        kind = hit[0]
        if kind == "tab":
            state.show_help = False
            state.view = hit[1]
            state.selected_idx = 0
            state.scroll_offset = 0
            return True
        if kind == "header_toggle":
            state.header_collapsed = not state.header_collapsed
            return True
        if kind == "toolbar_toggle":
            state.filters_collapsed = not state.filters_collapsed
            return True
        if kind == "filter":
            state.show_help = False
            state.view = "downloads"
            state.status_filter = hit[1]
            state.selected_idx = 0
            state.scroll_offset = 0
            return True
        if kind == "key":
            return handle_key(mgr, hit[1], state)
        if kind == "inspector_cmd":
            _execute_command(mgr, state, hit[1], {})
            return True
        if kind == "inspector_tab":
            state.inspector_tab = hit[1]
            return True
        if kind == "mark_row":
            idx = hit[1]
            jobs = _filtered_jobs(mgr, state)
            if 0 <= idx < len(jobs):
                state.selected_idx = idx
                jid = jobs[idx].id
                if jid in state.marked:
                    state.marked.discard(jid)
                else:
                    state.marked.add(jid)
            return True
        if kind == "queue_conc_toggle":
            state.selected_idx = hit[1]
            return handle_key(mgr, "s", state)
        if kind == "sched_toggle":
            state.selected_idx = hit[1]
            return handle_key(mgr, " ", state)
        if kind == "setting_delta":
            state.selected_idx = hit[1]
            return _handle_settings_key(mgr, state, "LEFT" if hit[2] < 0 else "RIGHT")
        if kind == "setting_act":
            state.selected_idx = hit[1]
            return _handle_settings_key(mgr, state, "\r")
        if kind == "row":
            idx = hit[1]
            prev = state.selected_idx
            state.selected_idx = max(0, idx)
            if state.view == "downloads":
                # One click on a download opens its details.
                return handle_key(mgr, "\r", state)
            if prev == idx:
                if state.view == "events":
                    return handle_key(mgr, "\r", state)
                if state.view == "queues":
                    return handle_key(mgr, "e", state)
                if state.view == "schedules":
                    return handle_key(mgr, " ", state)
                if state.view == "settings":
                    return _handle_settings_key(mgr, state, "\r")
            return True
        return True

    # Fallback coordinates when hitboxes have not yet been computed (e.g., headless tests)
    if not state.hitboxes:
        if row == 3:
            spans = [(2, 13, "downloads"), (15, 23, "queues"), (25, 36, "schedules"), (38, 46, "events"), (48, 58, "settings")]
            for x0, x1, v in spans:
                if x0 <= col <= x1:
                    state.view = v
                    state.selected_idx = 0
                    state.scroll_offset = 0
                    return True
        elif row >= 7:
            state.selected_idx = max(0, state.scroll_offset + (row - 7))
    return True


def _read_clipboard() -> str:
    """Best-effort clipboard text read (Ctrl+V inside modal text fields)."""
    try:
        if os.name == "nt":
            cmd = ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"]
        elif sys.platform == "darwin":
            cmd = ["pbpaste"]
        else:
            cmd = ["wl-paste", "--no-newline"]
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
        return p.stdout or ""
    except Exception:
        return ""


def _paste_into_modal(modal: ModalState) -> bool:
    if not modal.fields:
        return False
    f = modal.fields[modal.focus_idx]
    if f.kind != "text":
        return False
    txt = _read_clipboard()
    if not txt:
        return False
    if modal.action_id == "submit_add" and f.key == "urls":
        txt = " ".join(txt.split())  # pasted URL list -> space separated
    s = str(f.value or "")
    pos = max(0, min(modal.cursor_pos, len(s)))
    f.value = s[:pos] + txt + s[pos:]
    modal.cursor_pos = pos + len(txt)
    return True


def handle_key(mgr, key, state: Optional[_TuiState] = None, *, interactive_prompt=None) -> bool:
    """Process one keypress or mouse tuple. Returns False to quit."""
    if not key:
        return True
    if key == "RESIZE":
        return True

    # Mouse events (ANSI SGR: ("MOUSE", btn, col, row))
    if isinstance(key, tuple) and key[0] == "MOUSE":
        _, btn, col, row = key
        return _handle_mouse_click(mgr, state, btn, col, row)

    if state is not None and state.modal is not None:
        if key == "\x16":  # Ctrl+V: paste clipboard into the focused text field
            _paste_into_modal(state.modal)
            return True
        keep, cmd, data = handle_modal_key(state.modal, key)
        if not keep:
            state.modal = None
        if cmd:
            try:
                _execute_command(mgr, state, cmd, data or {})
            except (ValueError, OSError) as e:
                state.notify(f"error: {e}")
        return True

    if state is not None and state.modal is None and not state.search_mode:
        if key == "I" and state.view == "downloads":
            state.focus = "inspector" if state.focus == "list" else "list"
            state.notify(f"focus: {state.focus}")
            return True
        if state.focus == "inspector":
            tabs = ("overview", "segments", "events")
            cur = tabs.index(state.inspector_tab) if state.inspector_tab in tabs else 0
            if key in ("\x1b", "I"):
                state.focus = "list"
                return True
            if key in ("[", "LEFT", "h"):
                state.inspector_tab = tabs[(cur - 1) % len(tabs)]
                return True
            if key in ("]", "RIGHT", "l"):
                state.inspector_tab = tabs[(cur + 1) % len(tabs)]
                return True
        if key == "H":
            state.header_collapsed = not state.header_collapsed
            return True

    if state is not None and state.search_mode:
        if key in ("\r", "\n", "\x1b"):
            state.search_mode = False
            if key == "\x1b":
                state.search_query = ""
        elif key in ("\x7f", "\b"):
            state.search_query = state.search_query[:-1]
        elif len(key) == 1 and key.isprintable():
            state.search_query += key
            state.selected_idx = 0
            state.scroll_offset = 0
        return True

    if state is not None and state.show_help and key in ("\x1b", "?", "q", " "):
        if key == "q":
            return False
        state.show_help = False
        return True

    if key == "\x1b":
        if state is not None and state.visual_anchor is not None:
            state.visual_anchor = None
            return True
        if state is not None and (state.search_query or state.marked):
            state.search_query = ""
            state.marked.clear()
        return True

    k = key.lower() if isinstance(key, str) else ""
    if k == "q":
        return False

    if state is not None:
        if key in (":", "\x0b"):
            state.modal = _open_palette(mgr, state)
            return True
        if key in ("m", "F2"):
            state.modal = _open_action_menu(mgr, state)
            return True
        if key == "F1":
            state.show_help = not state.show_help
            return True
        if key in ("\t", "]"):
            idx = _VIEWS.index(state.view)
            state.view = _VIEWS[(idx + 1) % len(_VIEWS)]
            state.selected_idx = 0
            state.scroll_offset = 0
            return True
        if key in ("BACKTAB", "["):
            idx = _VIEWS.index(state.view)
            state.view = _VIEWS[(idx - 1) % len(_VIEWS)]
            state.selected_idx = 0
            state.scroll_offset = 0
            return True
        if k == "s":
            if state.view == "queues":
                qs = mgr.list_queues()
                if qs and 0 <= state.selected_idx < len(qs):
                    q = qs[state.selected_idx]
                    qd = q if isinstance(q, dict) else q.__dict__
                    cur_c = int(qd.get("concurrency", 4))
                    nxt_c = 1 if cur_c > 1 else 4
                    mgr.add_queue(Queue(
                        name=qd["name"], concurrency=nxt_c,
                        priority=int(qd.get("priority", 0)),
                        speed_limit=int(qd.get("speed_limit", 0)),
                        default_dir=qd.get("default_dir"),
                    ))
                    state.notify(f"queue '{qd['name']}' concurrency = {nxt_c}")
                return True
            _toggle_seq_mode(mgr, state)
            return True

        # View-specific key handlers
        if state.view == "settings":
            if _handle_settings_key(mgr, state, key):
                if key not in ("+", "-", "a", "p", "r", "x", "?"):
                    return True

        elif state.view == "queues":
            qs = mgr.list_queues()
            sel_q = qs[state.selected_idx] if (qs and 0 <= state.selected_idx < len(qs)) else None
            if key in ("UP", "k"):
                if qs:
                    state.selected_idx = max(0, state.selected_idx - 1)
                return True
            if key in ("DOWN", "j"):
                if qs:
                    state.selected_idx = min(len(qs) - 1, state.selected_idx + 1)
                return True
            if k == "n":
                state.modal = _open_queue_modal(None)
                return True
            if k == "e" and sel_q is not None:
                state.modal = _open_queue_modal(sel_q)
                return True
            if k in ("d", "del") and sel_q is not None:
                qn = sel_q["name"] if isinstance(sel_q, dict) else sel_q.name
                if qn == "default":
                    state.notify("cannot delete default queue")
                else:
                    state.modal = ModalState(
                        kind="confirm", action_id="confirm_del_q", title="Delete Queue",
                        payload={"name": qn, "message": f"Delete queue '{qn}'? Jobs will move to 'default'."},
                        items=[{"label": "Delete Queue", "cmd": "do_delete_queue", "color": "red"},
                               {"label": "Cancel", "cmd": "noop", "color": "grey50"}],
                    )
                return True
            if key == " " and sel_q is not None:
                qn = sel_q["name"] if isinstance(sel_q, dict) else sel_q.name
                qjobs = [j for j in mgr.list() if j.queue == qn]
                if any(j.status in (Status.ACTIVE, Status.QUEUED) for j in qjobs):
                    for j in qjobs:
                        if j.status in (Status.ACTIVE, Status.QUEUED):
                            mgr.pause(j.id)
                    state.notify(f"paused queue '{qn}'")
                else:
                    for j in qjobs:
                        if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                            mgr.resume(j.id)
                    state.notify(f"resumed queue '{qn}'")
                return True

        elif state.view == "schedules":
            ss = mgr.list_schedules()
            sel_s = ss[state.selected_idx] if (ss and 0 <= state.selected_idx < len(ss)) else None
            if key in ("UP", "k"):
                if ss:
                    state.selected_idx = max(0, state.selected_idx - 1)
                return True
            if key in ("DOWN", "j"):
                if ss:
                    state.selected_idx = min(len(ss) - 1, state.selected_idx + 1)
                return True
            if k == "n":
                state.modal = _open_schedule_modal(mgr, None)
                return True
            if k == "e" and sel_s is not None:
                state.modal = _open_schedule_modal(mgr, sel_s)
                return True
            if key == " " and sel_s is not None and hasattr(mgr, "toggle_schedule"):
                sid = sel_s["id"] if isinstance(sel_s, dict) else sel_s.id
                en = mgr.toggle_schedule(sid)
                state.notify(f"schedule {sid[:8]} {'enabled' if en else 'disabled'}")
                return True
            if k in ("d", "del") and sel_s is not None:
                sid = sel_s["id"] if isinstance(sel_s, dict) else sel_s.id
                state.modal = ModalState(
                    kind="confirm", action_id="confirm_del_s", title="Delete Schedule",
                    payload={"id": sid, "message": f"Delete schedule {sid[:8]}?"},
                    items=[{"label": "Delete", "cmd": "do_delete_schedule", "color": "red"},
                           {"label": "Cancel", "cmd": "noop", "color": "grey50"}],
                )
                return True

        elif state.view == "events":
            evs = mgr.store.list_events(100)
            if state.event_filter != "all":
                evs = [e for e in evs if state.event_filter in str(e.get("type", "")).lower()]
            if key in ("UP", "k"):
                if evs:
                    state.selected_idx = max(0, state.selected_idx - 1)
                return True
            if key in ("DOWN", "j"):
                if evs:
                    state.selected_idx = min(len(evs) - 1, state.selected_idx + 1)
                return True
            if k == "f":
                ef_opts = ("all", "completed", "failed", "paused", "canceled", "schedule")
                state.event_filter = ef_opts[(ef_opts.index(state.event_filter) + 1) % len(ef_opts)]
                state.selected_idx = 0
                return True
            if key in ("\r", "\n") and evs and 0 <= state.selected_idx < len(evs):
                ev = evs[state.selected_idx]
                rows = [(k2, json.dumps(v2) if isinstance(v2, (dict, list)) else str(v2)) for k2, v2 in ev.items()]
                state.modal = ModalState(kind="detail", action_id="event_detail", title="Event Details", payload={"rows": rows})
                return True

        # Downloads view controls
        if state.view == "downloads":
            jobs = _filtered_jobs(mgr, state)
            sel_job = jobs[state.selected_idx] if (jobs and 0 <= state.selected_idx < len(jobs)) else None

            if key in ("UP", "k"):
                if jobs:
                    state.selected_idx = max(0, state.selected_idx - 1)
                _extend_visual(mgr, state)
                return True
            if key in ("DOWN", "j"):
                if jobs:
                    state.selected_idx = min(len(jobs) - 1, state.selected_idx + 1)
                _extend_visual(mgr, state)
                return True
            if key == "PGUP":
                state.selected_idx = max(0, state.selected_idx - 10)
                return True
            if key == "PGDN" and jobs:
                state.selected_idx = min(len(jobs) - 1, state.selected_idx + 10)
                return True
            if key == "HOME":
                state.selected_idx = 0
                return True
            if key == "END" and jobs:
                state.selected_idx = len(jobs) - 1
                return True
            if key in ("1", "2", "3", "4", "5", "6"):
                state.status_filter = _FILTERS[int(key) - 1]
                state.selected_idx = 0
                state.scroll_offset = 0
                return True
            if k == "o":
                state.sort_by = _SORTS[(_SORTS.index(state.sort_by) + 1) % len(_SORTS)]
                state.notify(f"sort: {state.sort_by}")
                return True
            if key == "v" and sel_job is not None:
                state.visual_anchor = None
                if sel_job.id in state.marked:
                    state.marked.discard(sel_job.id)
                else:
                    state.marked.add(sel_job.id)
                if state.selected_idx < len(jobs) - 1:
                    state.selected_idx += 1
                return True
            if key == "V":
                if state.visual_anchor is None:
                    state.visual_anchor = state.selected_idx
                    if jobs:
                        state.marked.add(jobs[state.selected_idx].id)
                    state.notify("VISUAL: ↑/↓ extends selection · Esc ends")
                else:
                    state.visual_anchor = None
                    state.notify("visual selection ended")
                return True
            if key == "T":
                state.filters_collapsed = not state.filters_collapsed
                return True
            if key == "i":
                tabs = ("overview", "segments", "events")
                cur = tabs.index(state.inspector_tab) if state.inspector_tab in tabs else 0
                state.inspector_tab = tabs[(cur + 1) % len(tabs)]
                state.notify(f"inspector tab: {state.inspector_tab}")
                return True
            if key == "A":
                state.visual_anchor = None
                if len(state.marked) == len(jobs):
                    state.marked.clear()
                else:
                    state.marked = {j.id for j in jobs}
                return True
            if key in ("\r", "\n") and sel_job is not None:
                state.modal = _open_job_detail_modal(sel_job)
                return True
            if key == " " and sel_job is not None:
                targets = [mgr.get(jid) for jid in state.marked] if state.marked else [sel_job]
                for tj in [t for t in targets if t]:
                    if tj.status in (Status.ACTIVE, Status.QUEUED):
                        mgr.pause(tj.id)
                    elif tj.status in (Status.PAUSED, Status.FAILED, Status.CANCELED):
                        mgr.resume(tj.id)
                state.notify("toggled pause/resume")
                return True
            if k == "e" and sel_job is not None:
                state.modal = _open_edit_job_modal(mgr, sel_job)
                return True
            if k == "c" and sel_job is not None:
                targets = list(state.marked) if state.marked else [sel_job.id]
                for tid in targets:
                    mgr.cancel(tid)
                state.notify(f"canceled {len(targets)} job(s)")
                return True
            if k in ("d", "del") and (sel_job is not None or state.marked):
                _execute_command(mgr, state, "open_delete", {})
                return True
            if key == "R" and sel_job is not None:
                mgr.refresh(sel_job.id)
                state.notify(f"requeued {sel_job.filename or sel_job.id}")
                return True
            if k == "l" and sel_job is not None:
                state.modal = _open_edit_job_modal(mgr, sel_job)
                return True
            if k == "f":
                state.modal = _open_folder_picker_modal(mgr)
                return True

    # Global shortcuts
    if k == "p":
        _execute_command(mgr, state, "pause_all", {}) if state else [
            mgr.pause(j.id) for j in mgr.list() if j.status in (Status.ACTIVE, Status.QUEUED)
        ]
    elif k == "r":
        _execute_command(mgr, state, "resume_all", {}) if state else [
            mgr.resume(j.id) for j in mgr.list() if j.status in (Status.PAUSED, Status.FAILED, Status.CANCELED)
        ]
    elif k == "x":
        _execute_command(mgr, state, "cancel_all", {}) if state else [
            mgr.cancel(j.id) for j in mgr.list() if j.status in (Status.ACTIVE, Status.QUEUED, Status.PAUSED)
        ]
    elif k == "+":
        if hasattr(mgr, "set_concurrency"):
            mgr.set_concurrency(mgr.max_concurrent + 1)
        else:
            mgr.max_concurrent += 1
        if state:
            state.notify(f"concurrency = {mgr.max_concurrent}")
    elif k == "-":
        if hasattr(mgr, "set_concurrency"):
            mgr.set_concurrency(max(1, mgr.max_concurrent - 1))
        else:
            mgr.max_concurrent = max(1, mgr.max_concurrent - 1)
        if state:
            state.notify(f"concurrency = {mgr.max_concurrent}")
    elif k == "a":
        if state is not None:
            state.modal = _open_add_modal(mgr, state)
        else:
            try:
                url = (interactive_prompt("Add URL: ") if interactive_prompt else input("\nadd URL: ")).strip()
                if url:
                    mgr.add(url)
            except (EOFError, KeyboardInterrupt):
                pass
    elif k == "/":
        if state is not None:
            state.search_mode = True
            state.view = "downloads"
        else:
            prompt_search(mgr)
    elif k == "?":
        if state is not None:
            state.show_help = not state.show_help
        else:
            print("\nkeys: q p r x a / + - ?\n")
    return True


def _parse_ansi_csi(seq: str):
    if seq.startswith("<") and (seq.endswith("M") or seq.endswith("m")):
        parts = seq[1:-1].split(";")
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            btn, col, row = int(parts[0]), int(parts[1]), int(parts[2])
            if seq.endswith("M"):
                return ("MOUSE", btn, col, row)
            return None
    mapping = {
        "A": "UP", "B": "DOWN", "D": "LEFT", "C": "RIGHT",
        "H": "HOME", "F": "END", "Z": "BACKTAB",
        "1~": "HOME", "4~": "END", "3~": "DEL", "5~": "PGUP", "6~": "PGDN",
    }
    return mapping.get(seq)


_WIN_MOUSE_PREV_BTN = 0


def _win_console_types():
    import ctypes

    class _COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _SMALL_RECT(ctypes.Structure):
        _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short),
                    ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]

    class _CSBI(ctypes.Structure):
        _fields_ = [
            ("dwSize", _COORD), ("dwCursorPosition", _COORD),
            ("wAttributes", ctypes.c_uint16), ("srWindow", _SMALL_RECT),
            ("dwMaximumWindowSize", _COORD),
        ]

    class _MOUSE_EVENT(ctypes.Structure):
        _fields_ = [
            ("dwMousePosition", _COORD), ("dwButtonState", ctypes.c_uint32),
            ("dwControlKeyState", ctypes.c_uint32), ("dwEventFlags", ctypes.c_uint32),
        ]

    class _UCHAR(ctypes.Union):
        _fields_ = [("UnicodeChar", ctypes.c_wchar), ("AsciiChar", ctypes.c_char)]

    class _KEY_EVENT(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", ctypes.c_int32), ("wRepeatCount", ctypes.c_uint16),
            ("wVirtualKeyCode", ctypes.c_uint16), ("wVirtualScanCode", ctypes.c_uint16),
            ("uChar", _UCHAR), ("dwControlKeyState", ctypes.c_uint32),
        ]

    class _WBS_EVENT(ctypes.Structure):
        _fields_ = [("dwSize", _COORD)]

    class _MENU_EVENT(ctypes.Structure):
        _fields_ = [("dwCommandId", ctypes.c_uint32)]

    class _FOCUS_EVENT(ctypes.Structure):
        _fields_ = [("bSetFocus", ctypes.c_int32)]

    class _EVENT_UNION(ctypes.Union):
        _fields_ = [
            ("KeyEvent", _KEY_EVENT), ("MouseEvent", _MOUSE_EVENT),
            ("WindowBufferSizeEvent", _WBS_EVENT), ("MenuEvent", _MENU_EVENT),
            ("FocusEvent", _FOCUS_EVENT),
        ]

    class _INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", ctypes.c_uint16), ("Event", _EVENT_UNION)]

    return _INPUT_RECORD, _CSBI


def _win_read_event():
    """Read one actionable keyboard or mouse event directly from Win32 Console Input Buffer."""
    global _WIN_MOUSE_PREV_BTN
    import ctypes
    k32 = ctypes.windll.kernel32
    h_in = k32.GetStdHandle(-10)
    mode = ctypes.c_uint32()
    if not k32.GetConsoleMode(h_in, ctypes.byref(mode)):
        return _UNSET_CONSOLE
    h_out = k32.GetStdHandle(-11)
    _INPUT_RECORD, _CSBI = _win_console_types()
    vk_map = {
        0x26: "UP", 0x28: "DOWN", 0x25: "LEFT", 0x27: "RIGHT",
        0x21: "PGUP", 0x22: "PGDN", 0x24: "HOME", 0x23: "END",
        0x2E: "DEL", 0x70: "F1", 0x71: "F2",
    }

    cnt = ctypes.c_uint32()
    read_cnt = ctypes.c_uint32()
    rec = _INPUT_RECORD()
    while k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt)) and cnt.value > 0:
        if not k32.ReadConsoleInputW(h_in, ctypes.byref(rec), 1, ctypes.byref(read_cnt)) or read_cnt.value == 0:
            break
        etype = rec.EventType
        if etype == 0x0002:  # MOUSE_EVENT
            me = rec.Event.MouseEvent
            csbi = _CSBI()
            off_x, off_y = 0, 0
            if k32.GetConsoleScreenBufferInfo(h_out, ctypes.byref(csbi)):
                off_x = int(csbi.srWindow.Left)
                off_y = int(csbi.srWindow.Top)
            col = max(1, int(me.dwMousePosition.X) - off_x + 1)
            row = max(1, int(me.dwMousePosition.Y) - off_y + 1)
            flags = int(me.dwEventFlags)
            btns = int(me.dwButtonState)
            if flags == 0x0004:  # MOUSE_WHEELED
                delta = ctypes.c_short((btns >> 16) & 0xFFFF).value
                return ("MOUSE", 64 if delta > 0 else 65, col, row)
            if flags in (0, 2):  # click / double-click / release
                pressed_left = bool(btns & 0x0001)
                was_left = bool(_WIN_MOUSE_PREV_BTN & 0x0001)
                _WIN_MOUSE_PREV_BTN = btns
                if pressed_left and (flags == 2 or not was_left):
                    return ("MOUSE", 0, col, row)
            continue
        if etype == 0x0004:  # WINDOW_BUFFER_SIZE_EVENT
            return "RESIZE"
        if etype == 0x0001:  # KEY_EVENT
            ke = rec.Event.KeyEvent
            if not ke.bKeyDown:
                continue
            vk = int(ke.wVirtualKeyCode)
            if vk in vk_map:
                return vk_map[vk]
            if vk == 0x09:  # VK_TAB
                return "BACKTAB" if (int(ke.dwControlKeyState) & 0x0010) else "\t"
            if vk == 0x08:
                return "\b"
            if vk == 0x0D:
                return "\r"
            wch = ke.uChar.UnicodeChar
            if wch == "\x1b":
                # Check if ConPTY streamed an ANSI escape sequence inside KEY_EVENTs
                time.sleep(0.002)
                cnt2 = ctypes.c_uint32()
                if k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt2)) and cnt2.value > 0:
                    nxt_rec = _INPUT_RECORD()
                    if k32.ReadConsoleInputW(h_in, ctypes.byref(nxt_rec), 1, ctypes.byref(read_cnt)) and read_cnt.value:
                        if nxt_rec.EventType == 0x0001 and nxt_rec.Event.KeyEvent.bKeyDown:
                            c2 = nxt_rec.Event.KeyEvent.uChar.UnicodeChar
                            if c2 == "[":
                                buf = ""
                                while len(buf) < 24:
                                    c3 = ""
                                    if not (k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt2)) and cnt2.value > 0):
                                        time.sleep(0.002)
                                    if k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt2)) and cnt2.value > 0:
                                        if k32.ReadConsoleInputW(h_in, ctypes.byref(nxt_rec), 1, ctypes.byref(read_cnt)) and read_cnt.value:
                                            if nxt_rec.EventType == 0x0001 and nxt_rec.Event.KeyEvent.bKeyDown:
                                                c3 = nxt_rec.Event.KeyEvent.uChar.UnicodeChar
                                            else:
                                                continue
                                    if not c3:
                                        break
                                    buf += c3
                                    if c3.isalpha() or c3 == "~":
                                        break
                                return _parse_ansi_csi(buf)
                return "\x1b"
            if wch and wch != "\x00":
                return wch
    return None


_UNSET_CONSOLE = object()


def _nt_wait_kbhit(timeout: float = 0.004) -> bool:
    import msvcrt
    if msvcrt.kbhit():
        return True
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(0.0005)
        if msvcrt.kbhit():
            return True
    return False


def _real_stdio():
    sin = sys.stdin
    if not (sin and getattr(sin, "isatty", lambda: False)()):
        real_in = getattr(sys, "__stdin__", None)
        if real_in and getattr(real_in, "isatty", lambda: False)():
            sin = real_in
    sout = sys.stdout
    if not (sout and getattr(sout, "isatty", lambda: False)()):
        real_out = getattr(sys, "__stdout__", None)
        if real_out and getattr(real_out, "isatty", lambda: False)():
            sout = real_out
    return sin, sout


def _read_key():
    sin, _ = _real_stdio()
    try:
        if os.name == "nt":
            if sin and sin.isatty():
                ev = _win_read_event()
                if ev is not _UNSET_CONSOLE:
                    return ev
            import msvcrt
            if msvcrt.kbhit():
                ch = msvcrt.getch()
                if ch in (b"\x00", b"\xe0"):
                    sc = msvcrt.getch()
                    return {
                        b"H": "UP", b"P": "DOWN", b"K": "LEFT", b"M": "RIGHT",
                        b"S": "DEL", b"I": "PGUP", b"Q": "PGDN", b"G": "HOME", b"O": "END",
                        b";": "F1", b"<": "F2",
                    }.get(sc)
                if ch == b"\x1b":
                    if _nt_wait_kbhit(0.004):
                        nxt = msvcrt.getch()
                        if nxt == b"O" and _nt_wait_kbhit(0.004):
                            fc = msvcrt.getch()
                            return {b"P": "F1", b"Q": "F2", b"H": "HOME", b"F": "END"}.get(fc, "\x1b")
                        if nxt == b"[":
                            buf = ""
                            while len(buf) < 24 and (msvcrt.kbhit() or _nt_wait_kbhit(0.003)):
                                c = msvcrt.getch().decode(errors="ignore")
                                buf += c
                                if c.isalpha() or c == "~":
                                    break
                            return _parse_ansi_csi(buf)
                    return "\x1b"
                return ch.decode(errors="ignore")
            return None
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                if select.select([sys.stdin], [], [], 0.01)[0]:
                    nxt = sys.stdin.read(1)
                    if nxt == "O" and select.select([sys.stdin], [], [], 0.01)[0]:
                        fcode = sys.stdin.read(1)
                        return {"P": "F1", "Q": "F2"}.get(fcode, "\x1b")
                    if nxt == "[":
                        buf = ""
                        while select.select([sys.stdin], [], [], 0.01)[0] and len(buf) < 24:
                            c = sys.stdin.read(1)
                            buf += c
                            if c.isalpha() or c in ("~",):
                                break
                        return _parse_ansi_csi(buf)
                return "\x1b"
            return ch
    except Exception:
        return None
    return None


class _RawStdin:
    """Enable raw/cbreak input and SGR mouse reporting on POSIX & Windows consoles, restoring on exit."""

    def __init__(self, mouse: bool = True):
        self._fd = None
        self._old = None
        self._nt_in = None
        self._nt_out = None
        self._nt_old_in = None
        self._nt_old_out = None
        _, sout = _real_stdio()
        self._mouse = mouse and bool(sout and sout.isatty())

    def __enter__(self):
        global _WIN_MOUSE_PREV_BTN
        _WIN_MOUSE_PREV_BTN = 0
        sin, sout = _real_stdio()
        if os.name == "nt":
            if sin and sout and sin.isatty() and sout.isatty():
                try:
                    import ctypes
                    k32 = ctypes.windll.kernel32
                    h_in = k32.GetStdHandle(-10)
                    h_out = k32.GetStdHandle(-11)
                    in_mode = ctypes.c_uint32()
                    out_mode = ctypes.c_uint32()
                    if k32.GetConsoleMode(h_in, ctypes.byref(in_mode)):
                        self._nt_in = h_in
                        self._nt_old_in = in_mode.value
                        # Enable Mouse + ExtendedFlags + WindowInput; clear QuickEdit, LineInput, Echo, VT Input
                        # (So ConPTY & classic conhost deliver native MOUSE_EVENT + KEY_EVENT to ReadConsoleInputW)
                        new_in = (in_mode.value | 0x0080 | 0x0010 | 0x0008) & ~(0x0040 | 0x0002 | 0x0004 | 0x0200)
                        k32.SetConsoleMode(h_in, new_in)
                    if k32.GetConsoleMode(h_out, ctypes.byref(out_mode)):
                        self._nt_out = h_out
                        self._nt_old_out = out_mode.value
                        k32.SetConsoleMode(h_out, out_mode.value | 0x0004)
                except Exception:
                    pass
        elif sin and sin.isatty():
            try:
                import termios
                import tty
                self._fd = sin.fileno()
                self._old = termios.tcgetattr(self._fd)
                tty.setcbreak(self._fd)
            except Exception:
                self._old = None
        if self._mouse and sout:
            try:
                sout.write("\x1b[?1000h\x1b[?1006h")
                sout.flush()
            except Exception:
                pass
        return self

    def __exit__(self, *args):
        _, sout = _real_stdio()
        if self._mouse and sout:
            try:
                sout.write("\x1b[?1006l\x1b[?1000l")
                sout.flush()
            except Exception:
                pass
        if os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                if self._nt_in is not None and self._nt_old_in is not None:
                    k32.SetConsoleMode(self._nt_in, self._nt_old_in)
                if self._nt_out is not None and self._nt_old_out is not None:
                    k32.SetConsoleMode(self._nt_out, self._nt_old_out)
            except Exception:
                pass
        elif self._old is not None and self._fd is not None:
            try:
                import termios
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old)
            except Exception:
                pass


def run_tui(mgr, interval: float = 1.0):
    state = _TuiState(interval=interval)
    _apply_tui_prefs(state, _load_tui_prefs())
    _, sout = _real_stdio()

    if _HAS_RICH and sout and sout.isatty():
        console = Console()
        try:
            with Live(console=console, screen=True, auto_refresh=False, redirect_stdout=False, redirect_stderr=False) as live:
                with _RawStdin(mouse=True):
                    while True:
                        try:
                            live.update(
                                build_rich_renderable(mgr, state, term_width=console.width, term_height=console.height),
                                refresh=True,
                            )
                        except Exception as e:  # noqa
                            live.update(Panel(Text(f"OpenDL: backend unavailable ({e}). Retrying…", style="red"), title="OpenDL"), refresh=True)
                        end = time.time() + state.interval
                        while time.time() < end:
                            key = _read_key()
                            if key:
                                try:
                                    if not handle_key(mgr, key, state):
                                        return
                                    live.update(
                                        build_rich_renderable(mgr, state, term_width=console.width, term_height=console.height),
                                        refresh=True,
                                    )
                                except Exception as e:  # noqa
                                    state.notify(f"error: {e}")
                            time.sleep(0.03)
        except KeyboardInterrupt:
            return
        finally:
            _save_tui_prefs(state)
            if state.web_server is not None:
                try:
                    state.web_server.shutdown()
                    state.web_server.server_close()
                except Exception:
                    pass
                try:
                    from ..web.daemon import remove_daemon_info
                    if getattr(mgr, "db_path", None):
                        remove_daemon_info(mgr.db_path, only_pid=os.getpid())
                except Exception:
                    pass
        return

    with _RawStdin(mouse=False):
        try:
            while True:
                sys.stdout.write("\x1b[2J\x1b[H")
                try:
                    print(render_once(mgr))
                    print("[q]uit [p]ause-all [r]esume-all [x]cancel-all [a]dd [/]search [+/-]concurrency [?]help")
                except Exception as e:  # noqa
                    print(f"OpenDL: backend unavailable ({e}). Retrying…")
                sys.stdout.flush()
                end = time.time() + state.interval
                while time.time() < end:
                    key = _read_key()
                    if key:
                        try:
                            if not handle_key(mgr, key, state):
                                return
                        except Exception as e:  # noqa
                            print(f"OpenDL: command failed: {e}")
                    time.sleep(0.03)
        except KeyboardInterrupt:
            pass
        finally:
            _save_tui_prefs(state)
            if state.web_server is not None:
                try:
                    state.web_server.shutdown()
                    state.web_server.server_close()
                except Exception:
                    pass
                try:
                    from ..web.daemon import remove_daemon_info
                    if getattr(mgr, "db_path", None):
                        remove_daemon_info(mgr.db_path, only_pid=os.getpid())
                except Exception:
                    pass


def smoke(mgr) -> str:
    return render_once(mgr)
