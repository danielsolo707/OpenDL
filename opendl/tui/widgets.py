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

# Semantic status colors (Sea Glass TrueColor; safe fallback on 256/16-color terminals)
_STATUS_STYLE = {
    "active": "#38e8df",
    "queued": "#8a9bff",
    "paused": "#8896b8",
    "completed": "#34d399",
    "missing": "#fbbf24",
    "failed": "#fb7185",
    "canceled": "#6e7a99",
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

# 6 Sea Glass TrueColor palettes matching the Web Dashboard (5 Dark + 1 Light)
_SEA_GLASS_PALETTES: dict[str, dict[str, str]] = {
    "abyssal": {
        "name": "Abyssal",
        "accent": "#8a9bff",
        "accent2": "#38e8df",
        "surface": "#0c1121",
        "surface_hi": "#161e34",
        "row_sel": "#1a2442",
        "row_sel_dim": "#121a30",
        "row_marked": "#14293d",
        "border": "#263354",
        "border_focus": "#38e8df",
        "ink": "#eaf0ff",
        "muted": "#7e8fb8",
        "track": "#25314f",
        "pill_active": "bold #38e8df on #12384b",
        "pill_queued": "bold #8a9bff on #1f2454",
        "pill_paused": "#99a7c7 on #161e34",
        "pill_completed": "bold #34d399 on #12382c",
        "pill_missing": "bold #fbbf24 on #3d2f16",
        "pill_failed": "bold #fb7185 on #451c27",
        "pill_canceled": "#7785a6 on #141b2d",
    },
    "obsidian": {
        "name": "Obsidian Reef",
        "accent": "#38bdf8",
        "accent2": "#2dd4bf",
        "surface": "#09151a",
        "surface_hi": "#12252c",
        "row_sel": "#14303a",
        "row_sel_dim": "#0e2027",
        "row_marked": "#113638",
        "border": "#1e3a44",
        "border_focus": "#2dd4bf",
        "ink": "#e6fbfc",
        "muted": "#78a4ad",
        "track": "#1c333c",
        "pill_active": "bold #2dd4bf on #114242",
        "pill_queued": "bold #38bdf8 on #1a4659",
        "pill_paused": "#8fb2ba on #12252c",
        "pill_completed": "bold #4ade80 on #134232",
        "pill_missing": "bold #facc15 on #3d3118",
        "pill_failed": "bold #fb7185 on #472126",
        "pill_canceled": "#6d8c94 on #102026",
    },
    "amethyst": {
        "name": "Amethyst",
        "accent": "#c084fc",
        "accent2": "#60a5fa",
        "surface": "#130d22",
        "surface_hi": "#201738",
        "row_sel": "#291c47",
        "row_sel_dim": "#1b1330",
        "row_marked": "#1b2848",
        "border": "#38285c",
        "border_focus": "#c084fc",
        "ink": "#f2ebff",
        "muted": "#9a88bd",
        "track": "#30224f",
        "pill_active": "bold #60a5fa on #1a3552",
        "pill_queued": "bold #d8b4fe on #301957",
        "pill_paused": "#a898c7 on #201738",
        "pill_completed": "bold #34d399 on #163b33",
        "pill_missing": "bold #fbbf24 on #422f1a",
        "pill_failed": "bold #f472b6 on #4f1e32",
        "pill_canceled": "#8474a6 on #1a122e",
    },
    "volcanic": {
        "name": "Volcanic",
        "accent": "#fb923c",
        "accent2": "#38bdf8",
        "surface": "#17100d",
        "surface_hi": "#271c18",
        "row_sel": "#33221a",
        "row_sel_dim": "#221712",
        "row_marked": "#1a2f38",
        "border": "#472f24",
        "border_focus": "#fb923c",
        "ink": "#fff0e8",
        "muted": "#b08c7a",
        "track": "#3b271e",
        "pill_active": "bold #38bdf8 on #1b3842",
        "pill_queued": "bold #fb923c on #361c0f",
        "pill_paused": "#b89b8d on #271c18",
        "pill_completed": "bold #4ade80 on #1a3827",
        "pill_missing": "bold #facc15 on #4a3514",
        "pill_failed": "bold #fb7185 on #541e22",
        "pill_canceled": "#8c7063 on #211713",
    },
    "lunar": {
        "name": "Lunar Slate",
        "accent": "#60a5fa",
        "accent2": "#22d3ee",
        "surface": "#10151d",
        "surface_hi": "#1b222e",
        "row_sel": "#222c3d",
        "row_sel_dim": "#161d29",
        "row_marked": "#162e38",
        "border": "#2d3748",
        "border_focus": "#22d3ee",
        "ink": "#eef3fa",
        "muted": "#8a99b0",
        "track": "#273040",
        "pill_active": "bold #22d3ee on #183642",
        "pill_queued": "bold #60a5fa on #1a253b",
        "pill_paused": "#99a6ba on #1b222e",
        "pill_completed": "bold #34d399 on #16382d",
        "pill_missing": "bold #fbbf24 on #3d331d",
        "pill_failed": "bold #fb7185 on #452126",
        "pill_canceled": "#748299 on #151b24",
    },
    "seaglass": {
        "name": "Sea Glass Light",
        "accent": "#4e5ce6",
        "accent2": "#0e9f99",
        "surface": "#f1f2ef",
        "surface_hi": "#e2e6ef",
        "row_sel": "#d9e0f5",
        "row_sel_dim": "#e6e9f0",
        "row_marked": "#d1f0eb",
        "border": "#bcc4d6",
        "border_focus": "#4e5ce6",
        "ink": "#232940",
        "muted": "#5c6680",
        "track": "#cdd3e0",
        "pill_active": "bold #0c5452 on #c9f5ef",
        "pill_queued": "bold #1f2775 on #d6d9ff",
        "pill_paused": "#4d5670 on #e2e5ed",
        "pill_completed": "bold #185424 on #d2f7cc",
        "pill_missing": "bold #5e340a on #feeeb9",
        "pill_failed": "bold #8c1816 on #fde4e1",
        "pill_canceled": "#677088 on #e6e8ee",
    },
}

_LEGACY_THEME_ALIAS: dict[str, str] = {
    "magenta": "abyssal",
    "cyber": "obsidian",
    "nord": "lunar",
    "emerald": "obsidian",
    "amber": "volcanic",
    "cyan": "abyssal",
}

_THEMES = {k: (v["accent"], v["accent2"]) for k, v in _SEA_GLASS_PALETTES.items()}
_THEME_LIST = list(_THEMES.keys())


def _resolve_tui_palette(name: str) -> dict[str, str]:
    """Return the Sea Glass TrueColor palette dict for `name` (with legacy alias fallback)."""
    key = (name or "abyssal").strip().lower()
    key = _LEGACY_THEME_ALIAS.get(key, key)
    return _SEA_GLASS_PALETTES.get(key, _SEA_GLASS_PALETTES["abyssal"])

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


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    """Linearly interpolate two #rrggbb hex colors for smooth Sea Glass gradients."""
    try:
        h1, h2 = c1.lstrip("#"), c2.lstrip("#")
        r1, g1, b1 = int(h1[0:2], 16), int(h1[2:4], 16), int(h1[4:6], 16)
        r2, g2, b2 = int(h2[0:2], 16), int(h2[2:4], 16), int(h2[4:6], 16)
        r = int(round(r1 + (r2 - r1) * t))
        g = int(round(g1 + (g2 - g1) * t))
        b = int(round(b1 + (b2 - b1) * t))
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return c2


def _bar(
    pct: float,
    width: int = 12,
    color: str = "#38e8df",
    *,
    show_pct: bool = True,
    gradient: Optional[tuple[str, str]] = None,
    track_color: str = "#25314f",
) -> "Text | str":
    """Render a thin single-line Sea Glass progress bar (`━` filled, dim `╌` empty; ASCII fallback `#`/`-`)."""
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
            if gradient and gradient[0].startswith("#") and gradient[1].startswith("#") and filled > 1:
                denom = max(1, filled - 1)
                for idx_c in range(filled):
                    parts.append((ch_fill, _lerp_hex(gradient[0], gradient[1], idx_c / denom)))
            else:
                parts.append((fill_s, color))
        if empty_s:
            parts.append((empty_s, track_color))
        if pct_s:
            pct_style = "grey54" if pct <= 0.0 else ("grey74" if pct >= 100.0 else "grey85")
            parts.append((pct_s, pct_style))
        return Text.assemble(*parts)
    return f"{fill_s}{empty_s}{pct_s}"


def _stream_bar(
    width: int = 12,
    color: str = "#38e8df",
    *,
    show_label: bool = True,
    track_color: str = "#25314f",
) -> "Text | str":
    """Animated streaming bar for unknown-size active downloads (never stuck at 0%)."""
    w = max(4, int(width))
    use_uni = _unicode_bar_safe()
    ch_hi = "━" if use_uni else "="
    ch_lo = "╌" if use_uni else "-"
    seg_w = max(2, min(4, w // 3))
    pos = int(time.time() * 7) % (w + seg_w)
    lo_idx = max(0, pos - seg_w)
    hi_idx = min(w, pos)
    left_s = ch_lo * lo_idx
    mid_s = ch_hi * max(0, hi_idx - lo_idx)
    right_s = ch_lo * max(0, w - hi_idx)
    lbl = " strm" if show_label else ""
    if _HAS_RICH and Text is not None:
        parts = []
        if left_s:
            parts.append((left_s, track_color))
        if mid_s:
            parts.append((mid_s, f"bold {color}"))
        if right_s:
            parts.append((right_s, track_color))
        if lbl:
            parts.append((lbl, f"bold {color}"))
        return Text.assemble(*parts)
    return f"{left_s}{mid_s}{right_s}{lbl}"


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
