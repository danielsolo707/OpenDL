"""Shared TUI formatting, semantic styles, thin progress bars, and responsive layout helpers."""
from __future__ import annotations

import os
import sys
import time
from typing import Optional
from urllib.parse import urlparse

from ..core.model import Status
from ..core.net import format_bytes, format_eta

try:
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    Text = None
    _HAS_RICH = False

from .modals import hit_style, pill

# Semantic status colors (brand magenta is reserved for chrome only)
_STATUS_STYLE = {
    "active": "cyan",
    "queued": "sky_blue3",
    "paused": "grey54",
    "completed": "#4ea864",
    "missing": "#d29922",
    "failed": "#f85149",
    "canceled": "grey46",
}

_STATUS_ICON = {
    "active": "↓",
    "queued": "·",
    "paused": "=",
    "completed": "✓",
    "missing": "!",
    "failed": "✗",
    "canceled": "-",
}

_THEMES = {
    "magenta": ("magenta", "cyan"),
    "cyber": ("bright_magenta", "bright_cyan"),
    "nord": ("steel_blue1", "cyan"),
    "emerald": ("green", "bright_green"),
    "amber": ("yellow", "bright_yellow"),
}
_THEME_LIST = list(_THEMES.keys())

_SORT_WORDS = {
    "created_desc": "newest first",
    "created_asc": "oldest first",
    "priority": "priority",
    "progress": "progress",
    "speed": "fastest",
    "size": "largest",
    "status": "status",
    "name": "name",
}

_SORT_SHORT = {
    "created_desc": "↓ date",
    "created_asc": "↑ date",
    "priority": "↓ prio",
    "progress": "↓ prog",
    "speed": "↓ speed",
    "size": "↓ size",
    "status": "status",
    "name": "name",
}

_SPARK = "▁▂▃▄▅▆▇█"


def _human(n: float) -> str:
    return format_bytes(n)


def _sparkline(values: list) -> str:
    """Tiny sparkline from recent speed samples."""
    if not values:
        return ""
    peak = max(values) or 1.0
    last = len(_SPARK) - 1
    return "".join(_SPARK[min(last, int((max(0.0, float(v)) / peak) * last))] for v in values)


def _unicode_bar_safe() -> bool:
    """Check whether thin Unicode bar glyphs (━ and ╌) can encode on the active console."""
    if os.environ.get("OPENDL_ASCII", "").strip().lower() in ("1", "true", "yes"):
        return False
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        "━╌▸…".encode(enc)
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def _fmt_pct(pct: float) -> str:
    pct = max(0.0, min(100.0, float(pct)))
    if pct <= 0.0:
        return "0%"
    if pct >= 100.0:
        return "100%"
    if pct < 10.0:
        return f"{pct:.1f}%"
    return f"{int(round(pct))}%"


def _bar(pct: float, width: int = 12, color: str = "cyan", *, show_pct: bool = True) -> "Text | str":
    """Render a thin single-line progress bar (`━` filled, dim `╌` empty; ASCII fallback `#`/`-`)."""
    pct = max(0.0, min(100.0, float(pct)))
    filled = int(round(width * pct / 100.0))
    if pct > 0.0 and filled == 0 and width > 0:
        filled = 1
    if pct < 100.0 and filled == width and width > 1:
        filled = width - 1
    use_uni = _unicode_bar_safe()
    ch_fill = "━" if use_uni else "#"
    ch_empty = "╌" if use_uni else "-"
    fill_s = ch_fill * filled
    empty_s = ch_empty * (width - filled)
    pct_s = f" {_fmt_pct(pct):>4}" if show_pct else ""
    if _HAS_RICH and Text is not None:
        parts = []
        if fill_s:
            parts.append((fill_s, color))
        if empty_s:
            parts.append((empty_s, "grey35"))
        if pct_s:
            pct_style = "grey54" if pct <= 0.0 else ("grey74" if pct >= 100.0 else "grey85")
            parts.append((pct_s, pct_style))
        return Text.assemble(*parts)
    return f"{fill_s}{empty_s}{pct_s}"


def _eta_of(j) -> str:
    if j.status != Status.ACTIVE or not j.total or not j.speed or j.speed <= 0:
        return ""
    return format_eta((j.total - j.downloaded) / j.speed)


def _job_display_status(j) -> str:
    if j.status == Status.COMPLETED and getattr(j, "file_missing", False):
        return "missing"
    return j.status.value


def _format_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0:
        return ""
    if seconds < 1.0:
        return f"{seconds:.1f}s"
    if seconds < 60.0:
        return f"{seconds:.1f}s"
    total_s = int(round(seconds))
    m, s = divmod(total_s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def _format_timestamp(ts: Optional[float]) -> str:
    if not isinstance(ts, (int, float)) or ts <= 0:
        return ""
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _truncate_middle(text: str, max_len: int) -> str:
    """Truncate long paths or URLs in the middle so start (host/root) and end (filename) stay visible."""
    s = str(text or "")
    if max_len <= 0 or len(s) <= max_len:
        return s
    if max_len <= 5:
        return s[:max_len]
    # For URLs, try to keep scheme+host on the left and basename on the right
    if "://" in s:
        try:
            p = urlparse(s)
            head = f"{p.scheme}://{p.netloc}" if p.netloc else s[:max_len // 2]
            tail = os.path.basename(p.path.rstrip("/"))
            if tail and len(head) + len(tail) + 3 <= max_len:
                return f"{head}/…/{tail}"
        except Exception:
            pass
    # Keep slightly more of the tail (filename) than the middle path
    tail_len = max(4, (max_len - 1) // 2)
    head_len = max(3, max_len - 1 - tail_len)
    return s[:head_len] + "…" + s[-tail_len:]


def _common_display_suffix(names: list[str]) -> str:
    """If 3+ visible filenames share a redundant trailing suffix before the extension, return it."""
    if len(names) < 3:
        return ""
    stems = []
    for n in names:
        stem, _ext = os.path.splitext(n)
        if not stem:
            return ""
        stems.append(stem)
    rev = [s[::-1] for s in stems]
    common_rev = os.path.commonprefix(rev)
    if len(common_rev) < 6:
        return ""
    suffix = common_rev[::-1]
    # Only strip if it starts on a clean delimiter (`_`, `-`, ` `, `.`, `[`, `(`)
    for idx, ch in enumerate(suffix):
        if ch in ("_", "-", " ", ".", "[", "("):
            cand = suffix[idx:]
            if len(cand) >= 6 and all(len(s) > len(cand) + 4 for s in stems):
                return cand
            break
    return ""


def _format_filename(name: str, max_len: int, common_suffix: str = "") -> str:
    """Format a filename preserving the start and file extension; never cut the extension."""
    s = str(name or "")
    stem, ext = os.path.splitext(s)
    # Only treat reasonable extensions (<= 7 chars like .tar.gz / .mp4 / .zip) as extensions
    if len(ext) > 7 or " " in ext:
        stem, ext = s, ""
    if common_suffix and stem.endswith(common_suffix) and len(stem) > len(common_suffix) + 4:
        stem = stem[:-len(common_suffix)]
    disp = stem + ext
    if max_len <= 0 or len(disp) <= max_len:
        return disp
    if not ext or len(ext) + 4 >= max_len:
        return disp[:max(1, max_len - 1)] + "…"
    avail = max_len - len(ext) - 1
    return stem[:max(1, avail)] + "…" + ext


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


def _ui_btn(label: str, hit: tuple, variant: str = "link", accent: str = "cyan") -> "Text":
    """Render a crisp clickable action control without heavy background noise."""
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


def _choose_download_columns(
    pane_width: int,
    enabled_cols: set,
    has_multi_queues: bool,
    compact_padding: bool = False,
) -> tuple[list[str], int, int]:
    """Choose responsive columns by priority from pane_width.

    Returns `(optional_cols, bar_width, file_budget)`:
      - Always present: mark (2), File (min 26 when pane allows), Status (11)
      - Priority order: progress -> size -> speed -> eta -> queue (only if >1 queue)
    """
    # Panel border (2) + panel padding (2)
    inner = max(36, pane_width - 4)
    col_pad = 1 if compact_padding else 2  # Rich Table padding=(0,1) adds 2 cells between columns
    # Always-present columns: mark(2) + Status(11) + padding
    base_fixed = 2 + 11 + col_pad * 2
    min_file = 26 if inner >= 68 else (18 if inner >= 52 else 14)
    avail = inner - base_fixed - min_file

    bar_w = 12 if inner >= 68 else 8
    prog_w = bar_w + 6 + col_pad  # bar + " 100%" + inter-col padding

    candidates: list[tuple[str, int]] = [
        ("progress", prog_w),
    ]
    if "size" in enabled_cols:
        candidates.append(("size", 8 + col_pad))
    if "speed" in enabled_cols:
        candidates.append(("speed", 9 + col_pad))
    if "eta" in enabled_cols:
        candidates.append(("eta", 7 + col_pad))
    if "queue" in enabled_cols and has_multi_queues:
        candidates.append(("queue", 10 + col_pad))

    chosen: list[str] = []
    used = 0
    for col_name, col_w in candidates:
        if avail - used >= col_w:
            chosen.append(col_name)
            used += col_w

    # Conservative exact budget for File column so _format_filename preserves extensions
    # Account for Rich Table box.SIMPLE outer margins and inter-column padding
    file_budget = max(12, inner - base_fixed - used - 5)
    return chosen, bar_w, file_budget
