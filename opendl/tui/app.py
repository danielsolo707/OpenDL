"""Interactive TUI Control Center (`rich` Live screen when available; plain fallback; no-TTY safe).

Full-featured control from inside the panel (local DownloadManager or RemoteMgr):
  [m/F2/:/Ctrl+K] Menu (Actions & Help)   [?] Help tab   [a] Add / Batch   [s] Sequential 1-by-1
  [Space] Pause/Resume   [e] Edit   [c] Cancel   [d] Delete   [R] Retry   [Enter] Focus Inspector
  [v/V/A] Multi-select   [/] Search [o] Sort     [1..6] Filter            [Tab] Switch View
"""
from __future__ import annotations

import codecs
import collections
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

from ..core import default_state_dir
from ..core.errors import DownloadError
from ..core.model import (
    PRIORITY_HIGH,
    PRIORITY_LOW,
    PRIORITY_NORMAL,
    Queue,
    Schedule,
    Status,
    cycle_priority,
    parse_priority,
    priority_label,
    step_priority,
)
from ..core.net import parse_bytes
from .modals import (
    FormField,
    ModalState,
    handle_modal_key,
    submit_modal_form,
)
from .views import (
    _FILTERS,
    _VIEWS,
    build_rich_renderable as _build_rich_renderable_impl,
)
from .widgets import (
    _THEME_LIST,
    _eta_of,
    _format_duration,
    _format_timestamp,
    _human,
    _short_dir,
    _sparkline as _sparkline,
)

try:
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    _HAS_RICH = False

_BACKENDS = ["auto", "http", "aria2", "ytdlp", "qbittorrent"]
_PROXY_MODES = ["system", "direct", "custom"]
_DUP_POLICIES = ["smart", "resume", "skip", "rename", "overwrite", "error"]
_CSUM_TYPES = ["sha256", "sha1", "md5", "sha512"]
_SORTS = ("created_desc", "created_asc", "priority", "progress", "speed", "size", "status", "name")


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
        self.show_detail: bool = False
        self.view: str = "downloads"
        self.modal: Optional[ModalState] = None
        self.prev_conc: int = 4
        self.interval: float = max(0.2, float(interval))
        self.theme_override: Optional[str] = None
        self.web_server = None
        self.web_url: Optional[str] = None
        self.web_pair_code: Optional[str] = None
        self.toast: str = ""
        self.toast_until: float = 0.0
        self.hitboxes: list = []  # (row_1based, x0_1based, x1_1based, hit_tuple)
        self.inspector_tab: str = "overview"  # overview | progress | conns | events
        self.visual_anchor: Optional[int] = None
        self.speed_samples: list = []
        self.last_speed_sample: float = 0.0
        self.focus: str = "list"  # list | inspector
        self.wide_split: bool = True  # refreshed on every render: is the Inspector panel on screen?
        self.wide_term: bool = True  # refreshed on every render: is the terminal wide enough for a side panel?
        self.inspector_open: bool = False  # user preference: panel visible (persisted, opens on row click)
        self.checksum_results: dict = {}  # job_id -> verify_job_checksum() result, shown inline in Inspector
        self.filters_collapsed: bool = False
        self.density: str = "comfortable"  # comfortable | compact
        self.columns: set = {"speed", "size", "eta", "queue"}
        self.drop_mode: bool = False
        self.drop_hover: bool = False
        self.drop_flash_until: float = 0.0
        self._empty_drop_visible: bool = False
        self.ui_dirty: threading.Event = threading.Event()
        self._probe_lock: threading.Lock = threading.Lock()
        self._pending_probe: Optional[tuple] = None

    def notify(self, msg: str, ttl: float = 4.5) -> None:
        self.toast = msg
        self.toast_until = time.time() + ttl

    def queue_probe_result(self, modal: ModalState, info) -> None:
        with self._probe_lock:
            self._pending_probe = (modal, info)
        self.ui_dirty.set()

    def drain_probe_results(self, mgr) -> bool:
        with self._probe_lock:
            item = self._pending_probe
            self._pending_probe = None
        if item is None:
            return False
        modal, info = item
        cur_modal = self.modal
        if cur_modal is None or cur_modal is not modal:
            return False
        cur_modal.payload["probing"] = False
        cur_modal.payload["probe_done"] = True
        if info is not None:
            sz = getattr(info, "size", 0)
            if sz and sz > 0:
                cur_modal.payload["size"] = int(sz)
            fn = getattr(info, "filename", None)
            if fn and not cur_modal.payload.get("user_edited_fn"):
                for fld in cur_modal.fields:
                    if fld.key == "filename":
                        fld.value = str(fn)
                        if cur_modal.fields[cur_modal.focus_idx] is fld:
                            cur_modal.cursor_pos = len(fld.value)
                        break
        _refresh_drop_modal_state(mgr, cur_modal)
        return True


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
        "auto_categorize": getattr(mgr, "auto_categorize", False),
        "tui_theme": getattr(mgr, "tui_theme", os.environ.get("OPENDL_THEME", "abyssal")),
        "domain_limits": {},
        "domain_auth": {},
    }


_TUI_PREFS_FILE = "tui_prefs.json"
_TUI_PREF_FIELDS = ("view", "status_filter", "sort_by", "inspector_tab", "inspector_open", "density", "filters_collapsed")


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
    raw_itab = prefs.get("inspector_tab")
    if raw_itab == "segments":
        raw_itab = "progress"
    if raw_itab in ("overview", "progress", "conns", "events"):
        state.inspector_tab = raw_itab
    if isinstance(prefs.get("inspector_open"), bool):
        state.inspector_open = prefs["inspector_open"]
    if prefs.get("density") in ("comfortable", "compact"):
        state.density = prefs["density"]
    state.filters_collapsed = bool(prefs.get("filters_collapsed", False))
    cols = prefs.get("columns")
    if isinstance(cols, list):
        state.columns = {c for c in cols if c in ("speed", "size", "eta", "queue")}


def _save_tui_prefs(state: _TuiState, path: Optional[str] = None) -> None:
    data = {k: getattr(state, k) for k in _TUI_PREF_FIELDS}
    data["columns"] = sorted(state.columns)
    p = path or _tui_prefs_path()
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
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
    return [j for _, j in sorted(enumerate(jobs), key=lambda p: (-(getattr(p[1], "created", 0) or 0), -p[0]))]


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
        {"key": "auto_categorize", "label": "Auto Categorize", "val": "ON" if cfg.get("auto_categorize", False) else "OFF", "kind": "toggle"},
        {"key": "tui_theme", "label": "TUI Theme", "val": str(state.theme_override or cfg.get("tui_theme", "abyssal")), "kind": "cycle"},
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
            "val": f"RUNNING at {state.web_url}" if state.web_server else "STOPPED (Enter to start on :1700)",
            "kind": "action",
        })
    else:
        remote_url = getattr(mgr, "base", None) or "http://127.0.0.1:1700"
        rows.append({
            "key": "web_server",
            "label": "Connected Daemon",
            "val": str(remote_url),
            "kind": "action",
        })
    rows.append({
        "key": "daemon_token",
        "label": "Daemon Token & Extension",
        "val": "View / Copy token & browser URL",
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
        st_lbl = "missing" if (j.status == Status.COMPLETED and getattr(j, "file_missing", False)) else j.status.value
        speed = f"{_human(j.speed)}/s" if (j.status == Status.ACTIVE and j.speed) else ""
        size = _human(j.total) if j.total else ""
        lines.append(f"{j.id:<18}{fn:<28}{st_lbl:<11}{j.progress:>6}%{speed:>11}{size:>10} {_eta_of(j):>7}")
    return "\n".join(lines)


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


def build_rich_renderable(
    mgr,
    state: Optional[_TuiState] = None,
    term_width: Optional[int] = None,
    term_height: Optional[int] = None,
):
    state = state or _TuiState()
    return _build_rich_renderable_impl(
        mgr,
        state,
        mgr_config_fn=_mgr_config,
        filtered_jobs_fn=_filtered_jobs,
        settings_rows_fn=_settings_rows,
        term_width=term_width,
        term_height=term_height,
    )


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

def _open_unified_menu(mgr, state: _TuiState, tab: str = "actions") -> ModalState:
    """Unified Menu overlay with Actions (searchable, grouped) and Help tabs."""
    cfg = _mgr_config(mgr)
    save_dir = _short_dir(str(cfg.get("download_dir", ".")), 22)
    seq_state = "on" if mgr.max_concurrent == 1 else "off"
    insp_state = "on" if state.inspector_open else "off"

    items = [
        # DOWNLOADS
        {"section": "DOWNLOADS", "label": "Add download / batch URLs", "cmd": "open_add", "hint": "a"},
        {"section": "DOWNLOADS", "label": "Drop Zone (drag & drop)", "cmd": "open_drop_mode", "hint": "D"},
        {"section": "DOWNLOADS", "label": "Pause / resume selected", "cmd": "job_toggle", "hint": "Space"},
        {"section": "DOWNLOADS", "label": "Cycle priority (Low / Normal / High)", "cmd": "job_priority_cycle", "hint": "P"},
        {"section": "DOWNLOADS", "label": "Download first (start now)", "cmd": "job_prioritize_now", "hint": "!"},
        {"section": "DOWNLOADS", "label": "Edit selected", "cmd": "open_edit_job", "hint": "e"},
        {"section": "DOWNLOADS", "label": "Verify checksum", "cmd": "verify_checksum", "hint": ""},
        {"section": "DOWNLOADS", "label": "Retry / re-download selected", "cmd": "job_retry", "hint": "R"},
        {"section": "DOWNLOADS", "label": "Delete selected", "cmd": "open_delete", "hint": "d"},
        # ALL JOBS
        {"section": "ALL JOBS", "label": "Pause all", "cmd": "pause_all", "hint": "p"},
        {"section": "ALL JOBS", "label": "Resume all", "cmd": "resume_all", "hint": "r"},
        {"section": "ALL JOBS", "label": "Cancel all", "cmd": "cancel_all", "hint": "x"},
        {"section": "ALL JOBS", "label": "Clear finished", "cmd": "open_purge_done", "hint": ""},
        # VIEW
        {"section": "VIEW", "label": "Inspector", "state": insp_state, "cmd": "toggle_inspector", "hint": "I"},
        {"section": "VIEW", "label": "Go to Downloads", "cmd": "goto_view", "view": "downloads", "hint": ""},
        {"section": "VIEW", "label": "Go to Queues", "cmd": "goto_view", "view": "queues", "hint": ""},
        {"section": "VIEW", "label": "Go to Schedules", "cmd": "goto_view", "view": "schedules", "hint": ""},
        {"section": "VIEW", "label": "Go to Events", "cmd": "goto_view", "view": "events", "hint": ""},
        {"section": "VIEW", "label": "New Queue", "cmd": "open_new_queue", "hint": ""},
        {"section": "VIEW", "label": "New Schedule", "cmd": "open_new_sched", "hint": ""},
        # SETTINGS
        {"section": "SETTINGS", "label": "Sequential mode", "state": seq_state, "cmd": "toggle_seq", "hint": "s"},
        {"section": "SETTINGS", "label": "Save folder", "state": save_dir, "cmd": "open_folder_picker", "hint": "f"},
        {"section": "SETTINGS", "label": "All settings", "cmd": "goto_settings", "hint": "Tab"},
    ]
    return ModalState(
        kind="menu_overlay",
        action_id="unified_menu",
        title="Menu",
        items=items,
        payload={"tab": tab, "query": "", "help_scroll": 0},
    )


def _open_job_menu(job) -> ModalState:
    """Row-scoped context menu (right click on a download row), status-aware."""
    st = job.status.value
    is_missing = st == "completed" and getattr(job, "file_missing", False)
    items = [{"label": "Inspect", "cmd": "open_detail", "hint": "Enter"}]
    if st == "completed" and is_missing:
        items.append({"label": "Re-download missing file", "cmd": "job_retry", "hint": "R"})
    elif st == "completed":
        items.append({"label": "Verify checksum", "cmd": "verify_checksum", "hint": ""})
    elif st in ("active", "queued"):
        if st == "queued":
            items.append({"label": "Download first (start now)", "cmd": "job_prioritize_now", "hint": "!"})
        items.append({"label": "Pause", "cmd": "job_toggle", "hint": "Space"})
        items.append({"label": "Priority: High", "cmd": "job_set_priority", "priority": PRIORITY_HIGH, "hint": ">"})
        items.append({"label": "Priority: Normal", "cmd": "job_set_priority", "priority": PRIORITY_NORMAL, "hint": ""})
        items.append({"label": "Priority: Low", "cmd": "job_set_priority", "priority": PRIORITY_LOW, "hint": "<"})
        items.append({"label": "Edit", "cmd": "open_edit_job", "hint": "e"})
        items.append({"label": "Cancel (keep partial)", "cmd": "job_cancel", "hint": "c"})
    elif st == "paused":
        items.append({"label": "Download first (start now)", "cmd": "job_prioritize_now", "hint": "!"})
        items.append({"label": "Resume", "cmd": "job_toggle", "hint": "Space"})
        items.append({"label": "Priority: High", "cmd": "job_set_priority", "priority": PRIORITY_HIGH, "hint": ">"})
        items.append({"label": "Priority: Normal", "cmd": "job_set_priority", "priority": PRIORITY_NORMAL, "hint": ""})
        items.append({"label": "Priority: Low", "cmd": "job_set_priority", "priority": PRIORITY_LOW, "hint": "<"})
        items.append({"label": "Edit", "cmd": "open_edit_job", "hint": "e"})
        items.append({"label": "Cancel (keep partial)", "cmd": "job_cancel", "hint": "c"})
    else:  # failed | canceled
        items.append({"label": "Retry", "cmd": "job_retry", "hint": "R"})
        items.append({"label": "Edit", "cmd": "open_edit_job", "hint": "e"})
    items.append({"label": "Copy URL", "cmd": "copy_url", "hint": "y"})
    items.append({"label": "Delete (Keep or Purge)", "cmd": "open_delete", "hint": "d"})
    return ModalState(
        kind="menu",
        action_id="job_menu",
        title=f"Job · {job.id[:8]}",
        subtitle=job.filename or job.url or "",
        items=items,
    )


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
            FormField("auto_categorize", "Auto-Sort Subfolders", "toggle", bool(cfg.get("auto_categorize", False))),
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
            FormField("priority", "Priority", "text", "normal", placeholder="low / normal / high"),
            FormField("checksum", "Checksum", "text", "", placeholder="optional expected hash"),
            FormField("checksum_type", "Checksum Type", "cycle", "sha256", options=_CSUM_TYPES),
            FormField("extract", "Extract Archive", "toggle", False),
        ],
    )


def _strip_dropped_token(raw: str) -> str:
    """Normalize a single terminal-dropped path or URL token (PowerShell, CMD, POSIX, file://)."""
    s = raw.strip()
    if s.startswith("& "):
        s = s[2:].strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1].strip()
    if s.lower().startswith("file://"):
        from ..core.store import file_uri_to_path
        return file_uri_to_path(s)
    if os.name != "nt" and "\\ " in s:
        s = s.replace("\\ ", " ")
    return s


def _extract_urls_from_text(text: str) -> list[str]:
    import re
    found: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r'(?:https?|ftp|sftp)://[^\s"\'<>]+|magnet:\?[^\s"\'<>]+', text or "", re.IGNORECASE):
        u = m.group(0).rstrip(".,);]")
        if u and u not in seen:
            seen.add(u)
            found.append(u)
    return found


def _parse_dropped_payload(raw_text: str) -> Optional[dict]:
    """Parse dropped/pasted terminal text into a clean download intent dict."""
    text = (raw_text or "").strip()
    if not text:
        return None
    # 1) Check direct URLs / magnet links first
    urls = _extract_urls_from_text(text)
    if urls and not os.path.exists(_strip_dropped_token(text)):
        from urllib.parse import unquote, urlparse
        if len(urls) == 1:
            u = urls[0]
            low = u.lower()
            is_tor = low.startswith("magnet:") or low.split("?", 1)[0].endswith(".torrent")
            path_part = urlparse(u).path.rstrip("/")
            guess_fn = unquote(os.path.basename(path_part)) if (path_part and not low.startswith("magnet:")) else ""
            return {
                "kind": "torrent" if is_tor else "url",
                "badge": "TORRENT" if is_tor else "URL",
                "sources": [u],
                "filename": guess_fn,
                "size": 0,
                "source_display": u,
            }
        return {
            "kind": "batch",
            "badge": f"BATCH · {len(urls)} LINKS",
            "sources": urls,
            "filename": "",
            "size": 0,
            "source_display": f"{len(urls)} links ready to queue",
        }

    # 2) Check local file path(s) dropped onto the terminal
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    cand = _strip_dropped_token(lines[0] if len(lines) == 1 else text)
    if not cand:
        return None
    expanded = os.path.abspath(os.path.expanduser(cand))
    if os.path.isfile(expanded):
        bname = os.path.basename(expanded)
        low = bname.lower()
        try:
            fsize = os.path.getsize(expanded)
        except OSError:
            fsize = 0
        if low.endswith(".torrent"):
            return {
                "kind": "torrent",
                "badge": "TORRENT",
                "sources": [expanded],
                "filename": bname,
                "size": fsize,
                "source_display": f"{bname} ({_human(fsize)})" if fsize else bname,
            }
        if low.endswith((".txt", ".lst", ".urls")) and fsize <= 2 * 1024 * 1024:
            try:
                content = open(expanded, encoding="utf-8", errors="ignore").read()
            except OSError:
                content = ""
            batch_urls = _extract_urls_from_text(content)
            if batch_urls:
                return {
                    "kind": "batch",
                    "badge": f"BATCH · {len(batch_urls)} LINKS",
                    "sources": batch_urls,
                    "filename": "",
                    "size": 0,
                    "source_display": f"{len(batch_urls)} links from {bname}",
                }
        try:
            file_uri = Path(expanded).as_uri()
        except ValueError:
            file_uri = "file://" + expanded
        return {
            "kind": "file",
            "badge": "LOCAL FILE",
            "sources": [file_uri],
            "filename": bname,
            "size": fsize,
            "source_display": f"{expanded} ({_human(fsize)})" if fsize else expanded,
        }
    return None


def _check_dup_any_mgr(mgr, url: str, out_dir: str, filename: Optional[str]) -> dict:
    """Check duplicate status on either a local DownloadManager or a RemoteMgr."""
    if hasattr(mgr, "check_duplicate"):
        try:
            return mgr.check_duplicate(url, dest_dir=out_dir, filename=filename)
        except Exception:
            return {"exists": False}
    from ..web.daemon import _inspect_duplicate
    return _inspect_duplicate(mgr, url, out_dir, filename)


def _cached_free_disk_bytes(mgr, modal: ModalState, out_dir: str) -> int:
    norm_dir = os.path.normcase(os.path.abspath(os.path.expanduser(out_dir or ".")))
    if modal.payload.get("_cached_disk_dir") == norm_dir:
        return int(modal.payload.get("_cached_disk_free") or 0)
    if hasattr(mgr, "disk_free"):
        try:
            free_b = int(mgr.disk_free(out_dir) or 0)
        except Exception:
            free_b = 0
    else:
        from ..web.daemon import _free_disk_bytes
        free_b = _free_disk_bytes(out_dir)
    modal.payload["_cached_disk_dir"] = norm_dir
    modal.payload["_cached_disk_free"] = free_b
    return free_b


def _refresh_drop_modal_state(mgr, modal: ModalState) -> None:
    """Update live disk-space, size line, and duplicate fields inside the New Download modal."""
    cfg = _mgr_config(mgr)
    out_dir = str(cfg.get("download_dir", ".") or ".")
    fn_val = ""
    for fld in modal.fields:
        if fld.key == "output" and str(fld.value or "").strip():
            out_dir = str(fld.value).strip()
        elif fld.key == "filename":
            fn_val = str(fld.value or "").strip()

    free_b = _cached_free_disk_bytes(mgr, modal, out_dir)
    known_sz = int(modal.payload.get("size") or 0)
    probing = bool(modal.payload.get("probing"))
    sz_txt = _human(known_sz) if known_sz > 0 else ("checking…" if probing else "Unknown")
    disk_txt = f"  ·  Disk space: {_human(free_b)}" if free_b > 0 else ""
    modal.payload["size_line"] = f"Size: {sz_txt}{disk_txt}"

    sources = modal.payload.get("sources") or []
    if len(sources) == 1 and modal.payload.get("kind") != "batch":
        src0 = str(sources[0])
        if modal.payload.get("user_edited_fn"):
            # Explicit user rename clears duplicate match if the new filename doesn't collide.
            dup = _check_dup_any_mgr(mgr, src0, out_dir, fn_val or None)
        else:
            # First match by URL without locking to an unedited URL-guessed basename
            # (catches Content-Disposition/redirect/renamed/categorized duplicates immediately).
            dup = _check_dup_any_mgr(mgr, src0, out_dir, None)
            if dup.get("exists") and not modal.payload.get("probe_done") and modal.payload.get("kind") == "url":
                ex_name = str(dup.get("filename") or "")
                if ex_name and ex_name != fn_val:
                    for fld in modal.fields:
                        if fld.key == "filename":
                            fld.value = ex_name
                            if modal.fields[modal.focus_idx] is fld:
                                modal.cursor_pos = len(ex_name)
                            break
            elif not dup.get("exists") and fn_val:
                dup = _check_dup_any_mgr(mgr, src0, out_dir, fn_val)
    else:
        dup = {"exists": False}
    modal.payload["duplicate"] = dup
    ex_sz = int(dup.get("existing_size") or 0)
    modal.payload["dup_size_str"] = _human(ex_sz) if ex_sz > 0 else ""

    dup_idx = next((i for i, f in enumerate(modal.fields) if f.key == "on_duplicate"), None)
    if dup.get("exists"):
        dkind = str(dup.get("kind") or "file_exists")
        opts = ["resume", "overwrite", "rename"] if dkind == "incomplete" else ["rename", "overwrite"]
        if dup_idx is None:
            ins_at = max(0, len(modal.fields) - 1)
            modal.fields.insert(ins_at, FormField("on_duplicate", "Duplicate", "cycle", opts[0], options=opts))
            if modal.focus_idx >= ins_at:
                modal.focus_idx += 1
        else:
            fld = modal.fields[dup_idx]
            fld.options = opts
            if fld.value not in opts:
                fld.value = opts[0]
    elif dup_idx is not None:
        modal.fields.pop(dup_idx)
        if modal.focus_idx >= len(modal.fields):
            modal.focus_idx = max(0, len(modal.fields) - 1)


def _open_drop_download_modal(mgr, state: _TuiState, parsed: dict) -> ModalState:
    """Open the sleek FDM/Sea-Glass-inspired New Download modal for dropped/pasted sources."""
    cfg = _mgr_config(mgr)
    default_dir = str(cfg.get("download_dir", ".") or ".")
    sources = list(parsed.get("sources") or [])
    kind = str(parsed.get("kind") or "url")
    init_fn = str(parsed.get("filename") or "")
    init_sz = int(parsed.get("size") or 0)
    is_http = len(sources) == 1 and kind == "url" and str(sources[0]).lower().startswith(("http://", "https://"))

    fields: list[FormField] = [
        FormField("output", "Save to", "text", default_dir, placeholder="Save folder path"),
    ]
    if kind != "batch":
        fields.append(FormField("filename", "File name", "text", init_fn, placeholder="Auto-detect from server"))
    fields.append(FormField("paused", "Start paused", "toggle", False))

    modal = ModalState(
        kind="form",
        action_id="submit_drop_download",
        title="New Download",
        fields=fields,
        payload={
            "kind": kind,
            "badge": parsed.get("badge") or "URL",
            "sources": sources,
            "source_display": parsed.get("source_display") or (sources[0] if sources else ""),
            "size": init_sz,
            "probing": is_http,
            "probe_done": False,
            "user_edited_fn": False,
        },
    )
    _refresh_drop_modal_state(mgr, modal)

    if is_http and not os.environ.get("OPENDL_TUI_NO_PROBE"):
        url = str(sources[0])

        def _bg_probe() -> None:
            info = None
            try:
                from ..core.probe import probe as _probe_url
                info = _probe_url(
                    url,
                    timeout=5,
                    auth=getattr(mgr, "auth", None),
                    proxy_mode=getattr(mgr, "proxy_mode", "system"),
                    proxy_url=getattr(mgr, "proxy_url", "") or None,
                    retries=0,
                )
            except Exception:
                info = None
            if state.modal is modal:
                state.queue_probe_result(modal, info)

        threading.Thread(target=_bg_probe, daemon=True).start()
    return modal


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
    """Narrow-terminal fallback detail modal using the same status-aware fields as the Inspector."""
    st = job.status.value
    is_missing = st == "completed" and getattr(job, "file_missing", False)
    rows = [("ID", job.id), ("File", job.filename or "-")]
    if is_missing:
        rows.append(("Status", "missing on disk (deleted or moved)"))
    else:
        rows.append(("Status", st))
    if st == "active":
        rows.append(("Progress", f"{_human(job.downloaded)} / {_human(job.total) if job.total else '?'} ({job.progress:.1f}%)"))
        eta = _eta_of(job)
        rows.append(("Speed / ETA", f"{_human(job.speed)}/s" + (f" · ETA {eta}" if eta else "")))
        rows.append(("Queue / Prio", f"{job.queue} (prio {getattr(job, 'priority', 0)})"))
        rows.append(("Engine", f"{job.backend} · {job.protocol} · {getattr(job, 'connections', 4)} conns"))
    elif st in ("paused", "queued"):
        if job.progress > 0:
            rows.append(("Progress", f"{_human(job.downloaded)} / {_human(job.total) if job.total else '?'} ({job.progress:.1f}%)"))
        if job.total:
            rows.append(("Size", _human(job.total)))
        rows.append(("Queue / Prio", f"{job.queue} (prio {getattr(job, 'priority', 0)})"))
    elif st == "completed":
        size_v = job.total or job.downloaded
        if size_v:
            rows.append(("Size", _human(size_v)))
        comp_ts = _format_timestamp(getattr(job, "finished", None))
        if comp_ts:
            rows.append(("Completed", comp_ts))
        dur = getattr(job, "duration", None)
        if dur and dur > 0:
            rows.append(("Duration", _format_duration(dur)))
        avg = getattr(job, "avg_speed", None)
        if avg and avg > 0:
            rows.append(("Avg speed", f"{_human(avg)}/s"))
    elif st == "failed":
        if job.error:
            rows.append(("Error", job.error))
        rc = getattr(job, "retry_count", 0) or 0
        if rc > 0:
            rows.append(("Retries", str(rc)))

    if getattr(job, "speed_limit", 0):
        rows.append(("Limit", _human(job.speed_limit) + "/s"))
    if getattr(job, "checksum", None):
        rows.append(("Checksum", f"{getattr(job, 'checksum_type', 'sha256')}: {job.checksum}"))
    if checksum_info:
        if checksum_info.get("ok"):
            m = checksum_info.get("matched")
            tag = "MATCH" if m is True else ("MISMATCH" if m is False else "computed")
            rows.append(("Computed Hash", f"{checksum_info['checksum_type']}: {checksum_info['checksum']} ({tag})"))
        else:
            rows.append(("Computed Hash", f"error: {checksum_info.get('error')}"))
    if job.dest:
        rows.append(("Dest", job.dest))
    rows.append(("URL", job.url))

    if st == "completed" and is_missing:
        btns = [
            {"label": "Re-download", "hotkey": "R", "cmd": "job_retry"},
            {"label": "Copy URL", "hotkey": "y", "cmd": "copy_url"},
            {"label": "Delete", "hotkey": "d", "cmd": "open_delete"},
        ]
    elif st == "completed":
        btns = [
            {"label": "Copy URL", "hotkey": "y", "cmd": "copy_url"},
            {"label": "Delete", "hotkey": "d", "cmd": "open_delete"},
        ]
    elif st in ("failed", "canceled"):
        btns = [
            {"label": "Retry", "hotkey": "R", "cmd": "job_retry"},
            {"label": "Edit", "hotkey": "e", "cmd": "open_edit_job"},
            {"label": "Copy URL", "hotkey": "y", "cmd": "copy_url"},
            {"label": "Delete", "hotkey": "d", "cmd": "open_delete"},
        ]
    else:
        btns = [
            {"label": "Pause" if st in ("active", "queued") else "Resume", "hotkey": " ", "cmd": "job_toggle"},
            {"label": "Edit", "hotkey": "e", "cmd": "open_edit_job"},
            {"label": "Copy URL", "hotkey": "y", "cmd": "copy_url"},
            {"label": "Delete", "hotkey": "d", "cmd": "open_delete"},
        ]
    return ModalState(
        kind="detail", action_id="job_detail", title=f"Job Details · {job.id[:8]}",
        payload={"job_id": job.id, "rows": rows},
        items=btns,
    )


def _open_table_options(state: _TuiState) -> ModalState:
    def mark(on: bool) -> str:
        return "on" if on else "off"

    return ModalState(
        kind="menu", action_id="table_options", title="Table Columns & Density",
        items=[
            {"label": "Size column", "state": mark("size" in state.columns), "cmd": "toggle_column", "column": "size"},
            {"label": "Speed column", "state": mark("speed" in state.columns), "cmd": "toggle_column", "column": "speed"},
            {"label": "ETA column", "state": mark("eta" in state.columns), "cmd": "toggle_column", "column": "eta"},
            {"label": "Queue column (when >1 queue)", "state": mark("queue" in state.columns), "cmd": "toggle_column", "column": "queue"},
            {"label": "Row density", "state": state.density, "cmd": "toggle_density"},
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
        state.notify("Sequential mode ON (1-by-1)")
    else:
        target = max(2, state.prev_conc or 4)
        if hasattr(mgr, "set_concurrency"):
            mgr.set_concurrency(target)
        else:
            mgr.max_concurrent = target
        state.notify(f"Parallel mode ON (up to {mgr.max_concurrent} at once)")


def _open_daemon_token_modal(mgr, state: _TuiState) -> ModalState:
    """Show the active daemon URL and bearer token with one-key copy and dashboard launch."""
    from ..web.daemon import DEFAULT_DAEMON_PORT, _token_path, ensure_token

    tok = ""
    tok_path = ""
    if hasattr(mgr, "worker_id"):
        tok = ensure_token(mgr)
        tok_path = _token_path(mgr)
        url = state.web_url or f"http://127.0.0.1:{DEFAULT_DAEMON_PORT}/"
        status_txt = f"RUNNING ({url})" if state.web_server else f"STOPPED (press [o] or start Local Web Dashboard on :{DEFAULT_DAEMON_PORT})"
    else:
        tok = str(getattr(mgr, "token", None) or "")
        base = str(getattr(mgr, "base", None) or f"http://127.0.0.1:{DEFAULT_DAEMON_PORT}").rstrip("/") + "/"
        url = base
        status_txt = f"CONNECTED ({url})"

    rows = [
        ("Daemon URL", url),
        ("Status", status_txt),
        ("Bearer Token", tok or "(not set)"),
    ]
    if tok_path:
        rows.append(("Token File", tok_path))
    rows.append((
        "Extension Setup",
        "Open Dashboard ([o]) & click 'Connect Extension', or copy Token ([y]) into Extension Options.",
    ))
    btns = [
        {"label": "Copy Token", "hotkey": "y", "cmd": "copy_daemon_token"},
        {"label": "Copy URL", "hotkey": "u", "cmd": "copy_daemon_url"},
        {"label": "Open Dashboard", "hotkey": "o", "cmd": "open_dashboard_browser"},
    ]
    return ModalState(
        kind="detail",
        action_id="daemon_token",
        title="Daemon Token & Browser Extension",
        payload={"rows": rows, "token": tok, "url": url},
        items=btns,
    )


def _start_stop_local_web(mgr, state: _TuiState) -> None:
    if not hasattr(mgr, "worker_id"):
        state.modal = _open_daemon_token_modal(mgr, state)
        return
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
        state.web_pair_code = None
        state.notify("Web Dashboard stopped")
        return
    try:
        import secrets as _secrets
        from ..web.daemon import (
            DEFAULT_DAEMON_PORT,
            _ReuseThreadingHTTPServer,
            _make_handler,
            ensure_token,
            write_daemon_info,
        )
        tok = ensure_token(mgr)
        pair_code = _secrets.token_urlsafe(24)
        handler_cls = _make_handler(mgr, tok, pair_code=pair_code)
        used_fallback = False
        try:
            httpd = _ReuseThreadingHTTPServer(("127.0.0.1", DEFAULT_DAEMON_PORT), handler_cls)
        except OSError:
            httpd = _ReuseThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            used_fallback = True
        port = httpd.server_address[1]
        if getattr(mgr, "db_path", None):
            write_daemon_info(mgr, "127.0.0.1", port, "http")
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        state.web_server = httpd
        state.web_url = f"http://127.0.0.1:{port}/"
        state.web_pair_code = pair_code
        if used_fallback:
            state.notify(
                f"Web Dashboard: http://127.0.0.1:{port}/ (:{DEFAULT_DAEMON_PORT} busy · open 'Daemon Token & Extension' to pair)",
                ttl=8.0,
            )
        else:
            state.notify(
                f"Web Dashboard running at http://127.0.0.1:{port}/ · open 'Daemon Token & Extension' to view/copy token",
                ttl=8.0,
            )
    except Exception as e:
        state.notify(f"Could not start Web Dashboard: {e}")


def _show_job_details(mgr, state: _TuiState, job) -> None:
    """Focus the Inspector panel on wide screens, or open the fallback detail modal on narrow screens."""
    if state.wide_term:
        already_there = (
            state.inspector_open and state.focus == "inspector" and state.inspector_tab == "overview"
        )
        state.inspector_open = True
        state.focus = "inspector"
        state.inspector_tab = "overview"
        if not already_there:
            state.notify("inspector focused · [ ] switch tab · Esc back to list")
    else:
        state.modal = _open_job_detail_modal(job, checksum_info=state.checksum_results.get(job.id))


def _execute_command(mgr, state: _TuiState, cmd: str, data: dict) -> None:
    jobs = _filtered_jobs(mgr, state)
    sel_job = jobs[state.selected_idx] if (jobs and 0 <= state.selected_idx < len(jobs)) else None

    if cmd == "open_add":
        state.modal = _open_add_modal(mgr, state)
    elif cmd == "goto_view":
        state.view = data.get("view") or "downloads"
        state.selected_idx = 0
        state.scroll_offset = 0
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
    elif cmd == "toggle_inspector":
        handle_key(mgr, "I", state)
    elif cmd == "open_detail" and sel_job is not None:
        _show_job_details(mgr, state, sel_job)
    elif cmd == "verify_checksum":
        jid = data.get("job_id") or (sel_job.id if sel_job else None)
        if jid and hasattr(mgr, "verify_job_checksum"):
            res = mgr.verify_job_checksum(jid)
            state.checksum_results[jid] = res
            state.inspector_tab = "overview"
            if state.modal is not None and state.modal.action_id == "job_detail":
                job = mgr.get(jid)
                if job is not None:
                    state.modal = _open_job_detail_modal(job, checksum_info=res)
            elif state.wide_term:
                state.inspector_open = True
                state.focus = "inspector"
            if res.get("ok"):
                matched = res.get("matched")
                tag = "MATCH" if matched is True else ("MISMATCH" if matched is False else "computed")
                state.notify(f"{res.get('checksum_type')}: {tag} · {res.get('checksum')}", ttl=9.0)
            else:
                state.notify(f"checksum error: {res.get('error')}")
    elif cmd == "job_retry":
        target = mgr.get(data.get("job_id")) if data.get("job_id") else sel_job
        if target is not None:
            was_missing = target.status == Status.COMPLETED and getattr(target, "file_missing", False)
            mgr.refresh(target.id)
            verb = "re-downloading" if was_missing else "requeued"
            state.notify(f"{verb} {target.filename or target.id}")
    elif cmd in ("job_set_priority", "job_priority_cycle", "job_priority_step"):
        targets = [mgr.get(jid) for jid in state.marked] if state.marked else ([sel_job] if sel_job else [])
        targets = [t for t in targets if t is not None]
        if targets:
            last_lbl = ""
            for tj in targets:
                cur_p = int(getattr(tj, "priority", 0) or 0)
                if cmd == "job_set_priority":
                    new_p = parse_priority(data.get("priority", PRIORITY_NORMAL))
                elif cmd == "job_priority_cycle":
                    new_p = cycle_priority(cur_p)
                else:
                    new_p = step_priority(cur_p, int(data.get("delta", 0)))
                if hasattr(mgr, "set_priority"):
                    mgr.set_priority(tj.id, new_p)
                elif hasattr(mgr, "update_job"):
                    mgr.update_job(tj.id, priority=new_p)
                last_lbl = priority_label(new_p)
            if len(targets) == 1:
                state.notify(f"priority: {last_lbl} · {targets[0].filename or targets[0].id[:8]}")
            else:
                state.notify(f"priority: {last_lbl} ({len(targets)} jobs)")
    elif cmd == "job_prioritize_now":
        target = mgr.get(data.get("job_id")) if data.get("job_id") else sel_job
        if target is not None:
            if hasattr(mgr, "prioritize_now"):
                ok = mgr.prioritize_now(target.id)
            elif hasattr(mgr, "set_priority"):
                ok = mgr.set_priority(target.id, PRIORITY_HIGH, preempt=True)
            else:
                ok = False
            if ok:
                state.notify(f"downloading first (High): {target.filename or target.id[:8]}")
    elif cmd == "job_cancel" and sel_job is not None:
        mgr.cancel(sel_job.id)
        state.notify(f"canceled {sel_job.filename or sel_job.id}")
    elif cmd == "copy_url":
        jid = data.get("job_id") or (sel_job.id if sel_job else None)
        job = (mgr.get(jid) if jid else None) or sel_job
        if job is not None and job.url:
            ok = _write_clipboard(job.url)
            state.notify("URL copied to clipboard" if ok else "clipboard unavailable on this system")
    elif cmd == "copy_daemon_token":
        tok = str(data.get("token") or "")
        if not tok and hasattr(mgr, "worker_id"):
            from ..web.daemon import ensure_token
            tok = ensure_token(mgr)
        if tok:
            ok = _write_clipboard(tok)
            state.notify("Daemon token copied to clipboard" if ok else f"Token: {tok}")
        else:
            state.notify("No daemon token available")
    elif cmd == "copy_daemon_url":
        url = str(data.get("url") or state.web_url or getattr(mgr, "base", "") or "")
        if url:
            ok = _write_clipboard(url)
            state.notify(f"URL copied: {url}" if ok else f"URL: {url}")
    elif cmd == "open_dashboard_browser":
        import webbrowser as _wb
        from urllib.parse import quote as _quote
        if hasattr(mgr, "worker_id") and state.web_server is None:
            _start_stop_local_web(mgr, state)
        target = state.web_url or str(data.get("url") or getattr(mgr, "base", "") or "")
        if target:
            open_url = target
            if state.web_pair_code:
                open_url = f"{target.rstrip('/')}/#pair={_quote(state.web_pair_code, safe='')}"
                state.web_pair_code = None
            try:
                opened = bool(_wb.open(open_url))
            except Exception:
                opened = False
            state.notify(f"Opened {target}" if opened else f"Open {target} in your browser")
            if state.modal is not None and state.modal.action_id == "daemon_token":
                state.modal = _open_daemon_token_modal(mgr, state)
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
            state.checksum_results.pop(jid, None)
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
    elif cmd == "open_drop_mode":
        state.view = "downloads"
        state.drop_mode = not state.drop_mode
        state.focus = "list"
        if state.drop_mode:
            state.notify("Drop Zone ready · drag a file/URL onto the terminal or press Esc")
    elif cmd == "submit_drop_download":
        sources = list(data.get("sources") or [])
        if not sources:
            state.notify("no download source")
            return
        out_dir = str(data.get("output") or "").strip() or None
        fname = str(data.get("filename") or "").strip() or None
        start_paused = bool(data.get("paused"))
        dup_choice = str(data.get("on_duplicate") or "").strip().lower()
        on_dup = dup_choice if dup_choice in ("rename", "overwrite", "resume") else "rename"
        added = 0
        resumed = 0
        for src in sources:
            job = mgr.add(
                str(src),
                dest_dir=out_dir,
                filename=fname if len(sources) == 1 else None,
                on_duplicate=on_dup,
            )
            if start_paused and not getattr(job, "_duplicate", False) and job.status in (Status.QUEUED, Status.ACTIVE):
                mgr.pause(job.id)
            if getattr(job, "_duplicate_action", "") == "resumed":
                resumed += 1
            else:
                added += 1
        state.drop_mode = False
        state.drop_hover = False
        state.view = "downloads"
        if resumed and not added:
            state.notify(f"resumed {resumed} existing download(s)")
        elif start_paused:
            state.notify(f"added {added} download(s) (paused)")
        else:
            state.notify(f"started {added} download(s)")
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
        prio = parse_priority(data.get("priority", 0))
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
                priority=parse_priority(data.get("priority", 0)),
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
            nxt = not bool(cfg.get("auto_categorize", False))
            if hasattr(mgr, "update_config"):
                mgr.update_config(auto_categorize=nxt)
            state.notify(f"auto_categorize = {'ON' if nxt else 'OFF'}")
        elif sk == "tui_theme":
            cur = str(state.theme_override or cfg.get("tui_theme", "abyssal"))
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
        elif sk == "daemon_token" and key in ("\r", "\n", " "):
            state.modal = _open_daemon_token_modal(mgr, state)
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
        if state.modal is not None and state.modal.kind == "menu_overlay":
            return handle_key(mgr, "UP" if btn == 64 else "DOWN", state)
        return handle_key(mgr, "UP" if btn == 64 else "DOWN", state)
    if btn == 2:  # right click -> row context menu (Downloads view only)
        if state.view == "downloads":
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
        elif kind == "modal_tab":
            m.payload["tab"] = hit[1]
        elif kind == "modal_submit":
            data = submit_modal_form(m)
            cmd = m.action_id
            state.modal = None
            try:
                _execute_command(mgr, state, cmd, data)
            except (ValueError, OSError, RuntimeError, DownloadError) as e:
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
        elif kind == "modal_browse_native":
            from ..web.daemon import _pick_folder_native
            cur_out = ""
            for fld in m.fields:
                if fld.key == "output":
                    cur_out = str(fld.value or "").strip()
                    break
            chosen = _pick_folder_native(cur_out or getattr(mgr, "download_dir", ""))
            if chosen:
                for fld in m.fields:
                    if fld.key == "output":
                        fld.value = chosen
                        break
                if m.action_id == "submit_drop_download":
                    _refresh_drop_modal_state(mgr, m)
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
            state.view = hit[1]
            state.selected_idx = 0
            state.scroll_offset = 0
            return True
        if kind == "toolbar_toggle":
            state.filters_collapsed = not state.filters_collapsed
            return True
        if kind == "filter":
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
        if kind == "row_redownload":
            idx = hit[1]
            jobs = _filtered_jobs(mgr, state)
            if 0 <= idx < len(jobs):
                state.selected_idx = idx
                _execute_command(mgr, state, "job_retry", {"job_id": jobs[idx].id})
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
                state.focus = "list"
                if state.wide_term:
                    if not state.inspector_open:
                        state.inspector_open = True
                        state.notify("inspector opened · I to hide")
                    return True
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
        if row in (2, 3):
            spans = [(2, 13, "downloads"), (15, 23, "queues"), (25, 36, "schedules"), (38, 46, "events"), (48, 58, "settings")]
            for x0, x1, v in spans:
                if x0 <= col <= x1:
                    state.view = v
                    state.selected_idx = 0
                    state.scroll_offset = 0
                    return True
        elif row >= 6:
            state.selected_idx = max(0, state.scroll_offset + (row - 6))
    return True


def _read_clipboard_win32() -> Optional[str]:
    """Instant Win32 CF_UNICODETEXT clipboard reader (avoids slow PowerShell startup)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32.OpenClipboard.argtypes = [wintypes.HWND]
        u32.OpenClipboard.restype = wintypes.BOOL
        u32.CloseClipboard.argtypes = []
        u32.CloseClipboard.restype = wintypes.BOOL
        u32.GetClipboardData.argtypes = [wintypes.UINT]
        u32.GetClipboardData.restype = wintypes.HANDLE
        u32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k32.GlobalUnlock.restype = wintypes.BOOL
        CF_UNICODETEXT = 13
        if not u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        if not u32.OpenClipboard(None):
            return None
        try:
            handle = u32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = k32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr) or ""
            finally:
                k32.GlobalUnlock(handle)
        finally:
            u32.CloseClipboard()
    except Exception:
        return None


def _read_clipboard() -> str:
    """Best-effort clipboard text read (Ctrl+V inside modal text fields or main view)."""
    if os.name == "nt":
        fast = _read_clipboard_win32()
        if fast is not None:
            return fast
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


def _write_clipboard(text: str) -> bool:
    """Best-effort clipboard write (Copy URL / Copy Hash from the Inspector)."""
    if not text:
        return False
    if os.name == "nt":
        cmds = [["clip"]]
    elif sys.platform == "darwin":
        cmds = [["pbcopy"]]
    else:
        cmds = [["wl-copy"], ["xclip", "-selection", "clipboard"]]
    for cmd in cmds:
        try:
            if subprocess.run(cmd, input=text, text=True, timeout=5).returncode == 0:
                return True
        except Exception:
            continue
    return False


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
        txt = " ".join(txt.split())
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

    if state is not None:
        state.drain_probe_results(mgr)

    # Mouse events (ANSI SGR: ("MOUSE", btn, col, row))
    if isinstance(key, tuple) and key[0] == "MOUSE":
        _, btn, col, row = key
        return _handle_mouse_click(mgr, state, btn, col, row)

    # Bracketed paste / terminal drag-and-drop payload: ("PASTE", text)
    if isinstance(key, tuple) and key[0] == "PASTE":
        pasted = str(key[1] or "")
        if state is not None and state.modal is not None:
            if state.modal.fields:
                fld = state.modal.fields[state.modal.focus_idx]
                if fld.kind == "text":
                    clean_txt = _strip_dropped_token(pasted) if fld.key in ("output", "batch_file") else pasted.strip()
                    if state.modal.action_id == "submit_add" and fld.key == "urls":
                        clean_txt = " ".join(clean_txt.split())
                    s = str(fld.value or "")
                    pos = max(0, min(state.modal.cursor_pos, len(s)))
                    fld.value = s[:pos] + clean_txt + s[pos:]
                    state.modal.cursor_pos = pos + len(clean_txt)
                    if state.modal.action_id == "submit_drop_download":
                        if fld.key == "filename":
                            state.modal.payload["user_edited_fn"] = True
                        _refresh_drop_modal_state(mgr, state.modal)
            return True
        if state is not None:
            parsed = _parse_dropped_payload(pasted)
            if parsed:
                state.drop_mode = False
                state.drop_hover = False
                state.drop_flash_until = time.time() + 0.35
                state.view = "downloads"
                state.modal = _open_drop_download_modal(mgr, state, parsed)
            else:
                state.drop_hover = False
                state.notify("dropped text is not a URL or file")
        return True

    if state is not None and state.modal is not None:
        if key == "\x16":  # Ctrl+V: paste clipboard into the focused text field
            if _paste_into_modal(state.modal) and state.modal.action_id == "submit_drop_download":
                fld = state.modal.fields[state.modal.focus_idx]
                if fld.key == "filename":
                    state.modal.payload["user_edited_fn"] = True
                _refresh_drop_modal_state(mgr, state.modal)
            return True
        prev_modal = state.modal
        prev_vals = (
            {f.key: f.value for f in prev_modal.fields}
            if prev_modal.action_id == "submit_drop_download"
            else None
        )
        keep, cmd, data = handle_modal_key(state.modal, key)
        if not keep:
            state.modal = None
        elif prev_vals is not None and state.modal is prev_modal:
            cur_vals = {f.key: f.value for f in prev_modal.fields}
            if cur_vals.get("filename") != prev_vals.get("filename"):
                prev_modal.payload["user_edited_fn"] = True
            if cur_vals.get("output") != prev_vals.get("output") or cur_vals.get("filename") != prev_vals.get("filename"):
                _refresh_drop_modal_state(mgr, prev_modal)
        if cmd:
            try:
                _execute_command(mgr, state, cmd, data or {})
            except (ValueError, OSError) as e:
                state.notify(f"error: {e}")
        return True

    if state is not None and state.modal is None and not state.search_mode and key == "\x16":
        clip = _read_clipboard()
        parsed = _parse_dropped_payload(clip)
        if parsed:
            state.drop_mode = False
            state.drop_hover = False
            state.view = "downloads"
            state.modal = _open_drop_download_modal(mgr, state, parsed)
        else:
            state.notify("clipboard has no URL or file path")
        return True

    if state is not None and state.modal is None and not state.search_mode:
        if key == "I" and state.view == "downloads":
            if state.inspector_open:
                state.inspector_open = False
                state.focus = "list"
                state.notify("inspector hidden · I or a row click brings it back")
            elif state.wide_term:
                state.inspector_open = True
                state.focus = "inspector"
                state.notify("inspector shown · Esc back to list")
            else:
                state.notify("terminal too narrow for the inspector panel")
            return True
        if state.focus == "inspector":
            tabs = ("overview", "progress", "conns", "events")
            cur_tab = "progress" if state.inspector_tab == "segments" else state.inspector_tab
            cur = tabs.index(cur_tab) if cur_tab in tabs else 0
            if key == "\x1b":
                state.focus = "list"
                return True
            if key in ("[", "LEFT", "h"):
                state.inspector_tab = tabs[(cur - 1) % len(tabs)]
                return True
            if key in ("]", "RIGHT", "l"):
                state.inspector_tab = tabs[(cur + 1) % len(tabs)]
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

    if key == "\x1b":
        if state is not None and (state.drop_mode or state.drop_hover):
            state.drop_mode = False
            state.drop_hover = False
            return True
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
        if key in ("m", "F2", ":", "\x0b"):
            state.modal = _open_unified_menu(mgr, state, tab="actions")
            return True
        if key in ("?", "F1"):
            state.modal = _open_unified_menu(mgr, state, tab="help")
            return True
        if key == "D":
            _execute_command(mgr, state, "open_drop_mode", {})
            return True
        if key in ("g", "G"):
            cfg_t = _mgr_config(mgr)
            cur_t = str(state.theme_override or cfg_t.get("tui_theme", "abyssal")).lower()
            idx_t = _THEME_LIST.index(cur_t) if cur_t in _THEME_LIST else 0
            nxt_t = _THEME_LIST[(idx_t + 1) % len(_THEME_LIST)]
            state.theme_override = nxt_t
            if hasattr(mgr, "update_config"):
                mgr.update_config(tui_theme=nxt_t)
            state.notify(f"Sea Glass theme: {nxt_t}")
            return True
        if key in ("\t", "]"):
            idx = _VIEWS.index(state.view)
            state.view = _VIEWS[(idx + 1) % len(_VIEWS)]
            state.selected_idx = 0
            state.scroll_offset = 0
            state.focus = "list"
            state.visual_anchor = None
            return True
        if key in ("BACKTAB", "["):
            idx = _VIEWS.index(state.view)
            state.view = _VIEWS[(idx - 1) % len(_VIEWS)]
            state.selected_idx = 0
            state.scroll_offset = 0
            state.focus = "list"
            state.visual_anchor = None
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
                        on_success=qd.get("on_success"),
                        on_stop=qd.get("on_stop"),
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
                    if jobs:
                        state.selected_idx = max(0, min(state.selected_idx, len(jobs) - 1))
                        state.visual_anchor = state.selected_idx
                        state.marked.add(jobs[state.selected_idx].id)
                    else:
                        state.visual_anchor = 0
                    state.notify("VISUAL: ↑/↓ extends selection · Esc ends")
                else:
                    state.visual_anchor = None
                    state.notify("visual selection ended")
                return True
            if key == "T":
                state.filters_collapsed = not state.filters_collapsed
                return True
            if key == "i":
                if not state.inspector_open and state.wide_term:
                    state.inspector_open = True
                tabs = ("overview", "progress", "conns", "events")
                cur_tab = "progress" if state.inspector_tab == "segments" else state.inspector_tab
                cur = tabs.index(cur_tab) if cur_tab in tabs else 0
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
                _show_job_details(mgr, state, sel_job)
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
            if k == "y" and sel_job is not None:
                _execute_command(mgr, state, "copy_url", {})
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
                _execute_command(mgr, state, "job_retry", {})
                return True
            if key == "P" and (sel_job is not None or state.marked):
                _execute_command(mgr, state, "job_priority_cycle", {})
                return True
            if key == ">" and (sel_job is not None or state.marked):
                _execute_command(mgr, state, "job_priority_step", {"delta": 1})
                return True
            if key == "<" and (sel_job is not None or state.marked):
                _execute_command(mgr, state, "job_priority_step", {"delta": -1})
                return True
            if key == "!" and sel_job is not None:
                _execute_command(mgr, state, "job_prioritize_now", {})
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
        "200~": "PASTE_START",
    }
    return mapping.get(seq)


def _looks_like_drop_burst(text: str) -> bool:
    """Detect whether a rapid multi-character console burst is a dropped path or pasted URL."""
    s = (text or "").strip()
    if len(s) < 4:
        return False
    low = s.lower()
    if low.startswith(("http://", "https://", "ftp://", "sftp://", "magnet:", "file://", "& '", '& "', '"', "'")):
        return True
    if (len(s) >= 3 and s[1] == ":" and s[2] in ("\\", "/")) or s.startswith(("\\\\", "/")):
        return True
    if low.endswith((".torrent", ".txt", ".zip", ".rar", ".7z", ".iso", ".exe", ".msi", ".tar.gz", ".mp4")):
        return True
    return False


_WIN_MOUSE_PREV_BTN = 0
_WIN_PENDING_EVENTS: collections.deque = collections.deque()
_POSIX_RX_BUF = bytearray()
_POSIX_PASTE_START = b"\x1b[200~"
_POSIX_PASTE_END = b"\x1b[201~"
_WIN_TERMINAL_CLASSES = frozenset({
    "CASCADIA_HOSTING_WINDOW_CLASS",
    "ConsoleWindowClass",
    "PseudoConsoleWindow",
    "VirtualConsoleClass",
    "org.wezfurlong.wezterm",
    "Alacritty",
    "mintty",
})


class _WinDragHoverWatcher:
    """Detect external file/link drags hovering over our Windows terminal before drop."""

    def __init__(self, *, release_grace: float = 0.22):
        self._release_grace = release_grace
        self._enabled = sys.platform == "win32"
        self._hwnd: int = 0
        self._btn_was_down = False
        self._started_outside = False
        self._hovering = False
        self._dismissed_until_release = False
        self._release_grace_until = 0.0
        self._last_hwnd_check = 0.0
        self._ancestor_pids: Optional[set[int]] = None
        self._ctypes: Any = None
        self._wintypes: Any = None
        self._POINT: Any = None
        self._PROCESSENTRY32W: Any = None
        self._u32: Any = None
        self._k32: Any = None
        if self._enabled:
            self._init_win32()

    def _init_win32(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            class _PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260),
                ]

            u32 = ctypes.WinDLL("user32", use_last_error=True)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetConsoleWindow.argtypes = []
            k32.GetConsoleWindow.restype = wintypes.HWND
            u32.IsWindow.argtypes = [wintypes.HWND]
            u32.IsWindow.restype = wintypes.BOOL
            u32.IsWindowVisible.argtypes = [wintypes.HWND]
            u32.IsWindowVisible.restype = wintypes.BOOL
            u32.GetForegroundWindow.argtypes = []
            u32.GetForegroundWindow.restype = wintypes.HWND
            u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
            u32.GetAsyncKeyState.restype = ctypes.c_short
            u32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
            u32.GetCursorPos.restype = wintypes.BOOL
            u32.WindowFromPoint.argtypes = [_POINT]
            u32.WindowFromPoint.restype = wintypes.HWND
            u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u32.GetAncestor.restype = wintypes.HWND
            u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u32.GetWindowThreadProcessId.restype = wintypes.DWORD
            u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u32.GetClassNameW.restype = ctypes.c_int
            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
            k32.Process32FirstW.restype = wintypes.BOOL
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
            k32.Process32NextW.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            self._ctypes = ctypes
            self._wintypes = wintypes
            self._POINT = _POINT
            self._PROCESSENTRY32W = _PROCESSENTRY32W
            self._u32 = u32
            self._k32 = k32
            self._hwnd = self._resolve_terminal_hwnd()
        except Exception:
            self._enabled = False

    def _window_class(self, hwnd: int) -> str:
        if not hwnd:
            return ""
        buf = self._ctypes.create_unicode_buffer(128)
        if self._u32.GetClassNameW(hwnd, buf, 128) > 0:
            return str(buf.value or "")
        return ""

    def _collect_ancestor_pids(self) -> set[int]:
        if self._ancestor_pids is not None:
            return self._ancestor_pids
        parents: dict[int, tuple[int, str]] = {}
        snap = self._k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap and snap != self._ctypes.c_void_p(-1).value:
            try:
                pe = self._PROCESSENTRY32W()
                pe.dwSize = self._ctypes.sizeof(self._PROCESSENTRY32W)
                ok = self._k32.Process32FirstW(snap, self._ctypes.byref(pe))
                while ok:
                    parents[int(pe.th32ProcessID)] = (int(pe.th32ParentProcessID), str(pe.szExeFile or "").lower())
                    ok = self._k32.Process32NextW(snap, self._ctypes.byref(pe))
            finally:
                self._k32.CloseHandle(snap)
        chain: set[int] = set()
        cur = os.getpid()
        for _ in range(16):
            if cur in chain or cur not in parents:
                break
            ppid, exe = parents[cur]
            if exe in ("explorer.exe", "wininit.exe", "services.exe", "smss.exe"):
                break
            chain.add(cur)
            if not ppid or ppid == cur:
                break
            cur = ppid
        self._ancestor_pids = chain
        return chain

    def _resolve_terminal_hwnd(self) -> int:
        if sys.platform != "win32":
            return 0
        # 1) Legacy ConHost or direct visible console window
        con_hwnd = int(self._k32.GetConsoleWindow() or 0)
        if con_hwnd and self._u32.IsWindowVisible(con_hwnd):
            root = int(self._u32.GetAncestor(con_hwnd, 2) or con_hwnd)
            return root
        # 2) Ancestor process top-level terminal window (Windows Terminal, WezTerm, Alacritty, VS Code)
        anc = self._collect_ancestor_pids()
        allow_electron = bool(os.environ.get("TERM_PROGRAM"))
        found: list[tuple[int, int]] = []

        @self._ctypes.WINFUNCTYPE(self._wintypes.BOOL, self._wintypes.HWND, self._wintypes.LPARAM)
        def _enum_cb(hwnd, _lp):
            h = int(hwnd or 0)
            if not h or not self._u32.IsWindowVisible(h):
                return True
            pid = self._wintypes.DWORD()
            self._u32.GetWindowThreadProcessId(h, self._ctypes.byref(pid))
            if int(pid.value) not in anc:
                return True
            cls = self._window_class(h)
            if cls in _WIN_TERMINAL_CLASSES:
                prio = 0 if cls in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass") else 1
                found.append((prio, h))
            elif allow_electron and cls == "Chrome_WidgetWin_1":
                found.append((2, h))
            return True

        self._u32.EnumWindows(_enum_cb, 0)
        if found:
            found.sort(key=lambda pair: pair[0])
            return found[0][1]
        # 3) Fallback for Windows 11 def-term COM-launched Windows Terminal tabs
        if os.environ.get("WT_SESSION"):
            fg = int(self._u32.GetForegroundWindow() or 0)
            if fg and self._window_class(fg) in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
                return fg
        return 0

    def _window_under_cursor(self) -> int:
        pt = self._POINT()
        if not self._u32.GetCursorPos(self._ctypes.byref(pt)):
            return 0
        raw = int(self._u32.WindowFromPoint(pt) or 0)
        if not raw:
            return 0
        return int(self._u32.GetAncestor(raw, 2) or raw)

    def dismiss(self) -> None:
        self._hovering = False
        self._release_grace_until = 0.0
        self._dismissed_until_release = True

    def clear_after_drop(self) -> None:
        self._hovering = False
        self._started_outside = False
        self._release_grace_until = 0.0

    def step(self, lbtn_down: bool, under_hwnd: int, target_hwnd: int, now: float) -> bool:
        """Pure state transition helper (easy to unit test on any OS)."""
        if not target_hwnd:
            self._btn_was_down = lbtn_down
            self._hovering = False
            self._started_outside = False
            return False
        if lbtn_down and not self._btn_was_down:
            self._started_outside = (under_hwnd != target_hwnd)
            self._dismissed_until_release = False
            self._release_grace_until = 0.0
        if lbtn_down:
            if self._started_outside and not self._dismissed_until_release:
                self._hovering = (under_hwnd == target_hwnd)
            else:
                self._hovering = False
        else:
            if self._btn_was_down and self._hovering:
                self._release_grace_until = now + self._release_grace
            self._btn_was_down = False
            self._started_outside = False
            self._dismissed_until_release = False
            if self._release_grace_until > now:
                return True
            self._hovering = False
            return False
        self._btn_was_down = True
        return self._hovering

    def poll(self) -> bool:
        if not self._enabled:
            return False
        now = time.monotonic()
        if not self._hwnd or not self._u32.IsWindow(self._hwnd):
            if now - self._last_hwnd_check >= 0.5:
                self._last_hwnd_check = now
                self._hwnd = self._resolve_terminal_hwnd()
        try:
            lbtn_down = bool(self._u32.GetAsyncKeyState(0x01) & 0x8000)
            under = self._window_under_cursor()
        except Exception:
            return False
        return self.step(lbtn_down, under, self._hwnd, now)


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
    if _WIN_PENDING_EVENTS:
        return _WIN_PENDING_EVENTS.popleft()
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
            if flags & 0x0004:  # MOUSE_WHEELED
                delta = ctypes.c_short((btns >> 16) & 0xFFFF).value
                return ("MOUSE", 64 if delta > 0 else 65, col, row)
            if flags in (0, 2):  # click / double-click / release
                pressed_left = bool(btns & 0x0001)
                pressed_right = bool(btns & 0x0002)
                was_left = bool(_WIN_MOUSE_PREV_BTN & 0x0001)
                was_right = bool(_WIN_MOUSE_PREV_BTN & 0x0002)
                _WIN_MOUSE_PREV_BTN = btns
                if pressed_left and (flags == 2 or not was_left):
                    return ("MOUSE", 0, col, row)
                if pressed_right and not was_right:
                    return ("MOUSE", 2, col, row)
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
                                parsed_csi = _parse_ansi_csi(buf)
                                if parsed_csi == "PASTE_START":
                                    pbuf: list[str] = []
                                    end_t = time.monotonic() + 0.6
                                    while len(pbuf) < 65536 and time.monotonic() < end_t:
                                        if not (k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt2)) and cnt2.value > 0):
                                            time.sleep(0.002)
                                            continue
                                        if k32.ReadConsoleInputW(h_in, ctypes.byref(nxt_rec), 1, ctypes.byref(read_cnt)) and read_cnt.value:
                                            if nxt_rec.EventType == 0x0001 and nxt_rec.Event.KeyEvent.bKeyDown:
                                                pc = nxt_rec.Event.KeyEvent.uChar.UnicodeChar
                                                if pc and pc != "\x00":
                                                    pbuf.append(pc)
                                                    joined = "".join(pbuf[-6:])
                                                    if joined == "\x1b[201~":
                                                        del pbuf[-6:]
                                                        break
                                    return ("PASTE", "".join(pbuf))
                                return parsed_csi
                return "\x1b"
            if wch and wch != "\x00":
                # Detect legacy Windows ConHost drag-and-drop / paste bursts (buffered KeyEvents right behind wch)
                if wch.isprintable() and k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt)) and cnt.value >= 2:
                    burst = [wch]
                    nxt_rec = _INPUT_RECORD()
                    deadline = time.monotonic() + 0.04
                    while len(burst) < 4096 and time.monotonic() < deadline:
                        if not (k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt)) and cnt.value > 0):
                            time.sleep(0.001)
                            if not (k32.GetNumberOfConsoleInputEvents(h_in, ctypes.byref(cnt)) and cnt.value > 0):
                                break
                        if k32.ReadConsoleInputW(h_in, ctypes.byref(nxt_rec), 1, ctypes.byref(read_cnt)) and read_cnt.value:
                            if nxt_rec.EventType == 0x0001 and nxt_rec.Event.KeyEvent.bKeyDown:
                                bc = nxt_rec.Event.KeyEvent.uChar.UnicodeChar
                                if bc and bc != "\x00" and (bc.isprintable() or bc in ("\r", "\n", "\t")):
                                    burst.append(bc)
                                    deadline = time.monotonic() + 0.015
                    burst_str = "".join(burst)
                    if _looks_like_drop_burst(burst_str):
                        return ("PASTE", burst_str)
                    if len(burst) > 1:
                        _WIN_PENDING_EVENTS.extend(burst[1:])
                    return burst[0]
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


def _parse_posix_rx_buf(buf: bytearray, read_more=None):
    """Parse one event from a raw POSIX byte buffer without mixing buffered I/O and select()."""
    if not buf and read_more is not None:
        chunk = read_more(0.0)
        if chunk:
            buf.extend(chunk)
    if not buf:
        return None

    b0 = buf[0]
    if b0 == 0x1B:
        # Ensure we have follow-up bytes if they arrived in a closely following packet.
        if len(buf) == 1 and read_more is not None:
            chunk = read_more(0.015)
            if chunk:
                buf.extend(chunk)
        if len(buf) == 1:
            del buf[:1]
            return "\x1b"

        if buf[1:2] == b"O":
            if len(buf) < 3 and read_more is not None:
                chunk = read_more(0.015)
                if chunk:
                    buf.extend(chunk)
            if len(buf) >= 3:
                fcode = chr(buf[2])
                del buf[:3]
                return {"P": "F1", "Q": "F2", "H": "HOME", "F": "END"}.get(fcode, "\x1b")
            del buf[:1]
            return "\x1b"

        if buf[1:2] == b"[":
            # Wait briefly until a CSI terminator arrives (up to 32 bytes)
            pos = 2
            while True:
                while pos < len(buf) and pos < 34:
                    cb = buf[pos]
                    pos += 1
                    if 0x40 <= cb <= 0x7E:
                        seq = buf[2:pos].decode("ascii", errors="ignore")
                        parsed_csi = _parse_ansi_csi(seq)
                        if parsed_csi == "PASTE_START":
                            del buf[:pos]
                            # Accumulate until \x1b[201~ (handles single-chunk and split PTY writes!)
                            end_deadline = time.monotonic() + 1.0
                            while len(buf) < 131072:
                                end_idx = buf.find(_POSIX_PASTE_END)
                                if end_idx != -1:
                                    raw_paste = bytes(buf[:end_idx])
                                    del buf[:end_idx + len(_POSIX_PASTE_END)]
                                    return ("PASTE", raw_paste.decode("utf-8", errors="ignore"))
                                if read_more is None or time.monotonic() >= end_deadline:
                                    break
                                chunk = read_more(0.05)
                                if not chunk:
                                    break
                                buf.extend(chunk)
                                end_deadline = time.monotonic() + 0.25
                            raw_paste = bytes(buf)
                            buf.clear()
                            return ("PASTE", raw_paste.decode("utf-8", errors="ignore"))
                        del buf[:pos]
                        return parsed_csi
                if pos >= 34 or read_more is None:
                    break
                chunk = read_more(0.015)
                if not chunk:
                    break
                buf.extend(chunk)
            del buf[:1]
            return "\x1b"

        del buf[:1]
        return "\x1b"

    # Unbracketed paste/drop burst (e.g. terminal/PTY dropped raw URL or path without ESC[200~)
    if len(buf) >= 4:
        esc_pos = buf.find(b"\x1b")
        nl_pos = -1
        for sep_b in (b"\r", b"\n"):
            p = buf.find(sep_b)
            if p != -1 and (nl_pos == -1 or p < nl_pos):
                nl_pos = p
        cut = len(buf)
        if esc_pos != -1:
            cut = min(cut, esc_pos)
        if nl_pos != -1 and nl_pos > 0:
            cut = min(cut, nl_pos)
        if cut >= 4:
            cand = bytes(buf[:cut]).decode("utf-8", errors="ignore")
            if _looks_like_drop_burst(cand):
                consume = cut
                while consume < len(buf) and buf[consume] in (0x0D, 0x0A):
                    consume += 1
                del buf[:consume]
                return ("PASTE", cand)

    # Normal single character (supports multi-byte UTF-8)
    dec = codecs.getincrementaldecoder("utf-8")("ignore")
    for idx in range(min(4, len(buf))):
        ch = dec.decode(bytes([buf[idx]]), final=False)
        if ch:
            del buf[:idx + 1]
            return ch
        if read_more is not None and idx + 1 == len(buf):
            chunk = read_more(0.01)
            if chunk:
                buf.extend(chunk)
    b_raw = bytes(buf[:1])
    del buf[:1]
    return b_raw.decode("utf-8", errors="ignore") or None


def _posix_read_key(sin):
    import select
    fd = sin.fileno()

    def _read_more(timeout: float) -> bytes:
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            return b""
        try:
            return os.read(fd, 4096)
        except OSError:
            return b""

    return _parse_posix_rx_buf(_POSIX_RX_BUF, _read_more)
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
                            parsed_csi = _parse_ansi_csi(buf)
                            if parsed_csi == "PASTE_START":
                                pbuf_m: list[str] = []
                                _kbhit = getattr(msvcrt, "kbhit")
                                _getch = getattr(msvcrt, "getch")
                                while len(pbuf_m) < 65536 and (_kbhit() or _nt_wait_kbhit(0.05)):
                                    pbuf_m.append(_getch().decode(errors="ignore"))
                                    if "".join(pbuf_m[-6:]) == "\x1b[201~":
                                        del pbuf_m[-6:]
                                        break
                                return ("PASTE", "".join(pbuf_m))
                            return parsed_csi
                    return "\x1b"
                return ch.decode(errors="ignore")
            return None
        if not sin:
            return None
        return _posix_read_key(sin)
    except Exception:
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
                sout.write("\x1b[?1000h\x1b[?1006h\x1b[?2004h")
                sout.flush()
            except Exception:
                pass
        return self

    def __exit__(self, *args):
        _, sout = _real_stdio()
        if self._mouse and sout:
            try:
                sout.write("\x1b[?2004l\x1b[?1006l\x1b[?1000l")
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
        hover_watcher = _WinDragHoverWatcher()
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
                        animating = (
                            state.modal is None
                            and (state.drop_hover or state.drop_mode or (state.view == "downloads" and state._empty_drop_visible))
                        )
                        tick_len = 0.10 if animating else state.interval
                        end = time.time() + tick_len
                        while time.time() < end:
                            dirty = False
                            if state.ui_dirty.is_set():
                                state.ui_dirty.clear()
                                dirty = True
                            if state.modal is None:
                                hovering = hover_watcher.poll()
                                if hovering != state.drop_hover:
                                    state.drop_hover = hovering
                                    dirty = True
                            elif state.drop_hover:
                                state.drop_hover = False
                                hover_watcher.clear_after_drop()
                            key = _read_key()
                            if key:
                                try:
                                    if key == "\x1b" and state.drop_hover:
                                        hover_watcher.dismiss()
                                    if isinstance(key, tuple) and key[0] == "PASTE":
                                        hover_watcher.clear_after_drop()
                                    if not handle_key(mgr, key, state):
                                        return
                                    dirty = True
                                except Exception as e:  # noqa
                                    state.notify(f"error: {e}")
                                    dirty = True
                            if dirty:
                                break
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
