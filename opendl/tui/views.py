"""Rich TUI view builders: compact header, minimal bottom bar, responsive Downloads table, and status-aware Inspector."""
from __future__ import annotations

import io
import json
import os
import shutil
import time
from typing import Optional

from ..core.model import Schedule, Status, priority_label
from ..core.scheduler import next_fire_for
from .modals import hit_style, pill, render_modal_rich
from .widgets import (
    _SORT_SHORT,
    _SORT_WORDS,
    _STATUS_ICON,
    _STATUS_STYLE,
    _THEMES,
    _bar,
    _choose_download_columns,
    _common_display_suffix,
    _eta_of,
    _format_duration,
    _format_filename,
    _format_timestamp,
    _human,
    _job_display_status,
    _sparkline,
    _truncate_middle,
    _ui_btn,
)

try:
    from rich import box
    from rich.align import Align
    from rich.console import Console, Group
    from rich.layout import Layout
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    box = None
    Align = None
    Layout = None
    _HAS_RICH = False

_FILTERS = ("all", "active", "queued", "paused", "failed", "completed")
_FILTER_SHORT = {
    "all": "all", "active": "act", "queued": "q",
    "paused": "pau", "failed": "err", "completed": "done",
}
_VIEWS = ("downloads", "queues", "schedules", "events", "settings")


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
        return ""
    return nxt.strftime("%m-%d %H:%M") if nxt else ""


def _clamp_scroll(state, total_items: int, visible_rows: int) -> None:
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


def _update_hitboxes(renderable, state, width: int, height: int) -> None:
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


def _footer_item(key_txt: str, label: str, hit: tuple, accent2: str, *, emphasize: bool = False) -> "Text":
    """Quiet bottom-bar item: bold accent key + dim label, no colored background block."""
    lbl_style = f"bold {accent2}" if emphasize else "grey62"
    return Text.assemble(
        (key_txt, hit_style(f"bold {accent2}", hit)),
        (" " + label, hit_style(lbl_style, hit)),
    )


def _status_line_text(state, mgr, stats: dict) -> "Text":
    """Quiet line-2 status summary in plain words (no -- NORMAL --, tick, conc, or focus:insp)."""
    bits: list[tuple[str, str]] = []

    def _add(txt: str, style: str = "grey54"):
        if bits:
            bits.append((" · ", "grey35"))
        bits.append((txt, style))

    if state.visual_anchor is not None:
        _add("VISUAL", "bold #d29922")
    elif state.search_mode:
        _add("SEARCH", "bold #d29922")

    _add(state.view.title(), "grey62")

    if state.view == "downloads":
        _add(state.status_filter, "grey54")
        _add(_SORT_WORDS.get(state.sort_by, state.sort_by), "grey54")
    elif state.view == "events" and state.event_filter != "all":
        _add(f"filter: {state.event_filter}", "grey54")

    conc = getattr(mgr, "max_concurrent", 4)
    _add("one at a time" if conc == 1 else f"up to {conc} at once", "grey54")

    if state.search_query and not state.search_mode:
        _add(f"/{state.search_query}", "#d29922")
    if state.marked:
        _add(f"{len(state.marked)} marked", "cyan")
    missing_n = int(stats.get("missing", 0) or 0)
    if missing_n > 0 and state.view == "downloads":
        _add(f"{missing_n} missing on disk", "#d29922")

    return Text.assemble(*bits)


def _build_footer_bar(state, mgr, stats: dict, accent2: str, width: int) -> tuple["Text", int]:
    """Minimal 2-line bottom bar: quiet clickable shortcuts on line 1, plain-word status on line 2."""
    # Each entry: (priority_rank_lower_is_higher, key_label, text_label, hit, emphasize)
    if state.view == "queues":
        spec = [
            (1, "n", "new queue", ("key", "n"), False),
            (4, "␣", "pause", ("key", " "), False),
            (5, "e", "edit", ("key", "e"), False),
            (6, "d", "delete", ("key", "d"), False),
            (2, "m", "menu", ("key", "m"), True),
            (3, "q", "quit", ("key", "q"), False),
        ]
    elif state.view == "schedules":
        spec = [
            (1, "n", "new sched", ("key", "n"), False),
            (4, "␣", "toggle", ("key", " "), False),
            (5, "e", "edit", ("key", "e"), False),
            (6, "d", "delete", ("key", "d"), False),
            (2, "m", "menu", ("key", "m"), True),
            (3, "q", "quit", ("key", "q"), False),
        ]
    elif state.view == "events":
        spec = [
            (1, "f", "filter", ("key", "f"), False),
            (4, "↵", "inspect", ("key", "\r"), False),
            (2, "m", "menu", ("key", "m"), True),
            (3, "q", "quit", ("key", "q"), False),
        ]
    elif state.view == "settings":
        spec = [
            (1, "↵", "edit", ("key", "\r"), False),
            (4, "←→", "adjust", ("key", "RIGHT"), False),
            (5, "Esc", "downloads", ("tab", "downloads"), False),
            (2, "m", "menu", ("key", "m"), True),
            (3, "q", "quit", ("key", "q"), False),
        ]
    else:
        spec = [
            (1, "a", "add", ("key", "a"), False),
            (4, "␣", "pause", ("key", " "), False),
            (5, "d", "delete", ("key", "d"), False),
            (6, "I", "inspector", ("key", "I"), state.inspector_open),
            (2, "m", "menu", ("key", "m"), True),
            (3, "q", "quit", ("key", "q"), False),
        ]

    max_w = max(32, width - 4)
    sep = "   " if width >= 88 else "  "

    # Drop lowest-priority items first on narrow terminals so line 1 stays strictly 1 line
    kept = list(spec)
    while len(kept) > 3:
        rendered_len = sum(len(k) + 1 + len(lbl) for _, k, lbl, _, _ in kept) + len(sep) * (len(kept) - 1)
        if rendered_len <= max_w:
            break
        drop_idx = max(range(len(kept)), key=lambda i: kept[i][0])
        kept.pop(drop_idx)

    line1 = Text(" ")
    for idx, (_prio, k_lbl, txt_lbl, hit, emph) in enumerate(kept):
        if idx > 0:
            line1.append(sep)
        line1.append_text(_footer_item(k_lbl, txt_lbl, hit, accent2, emphasize=emph))

    line2 = Text(" ")
    st_txt = _status_line_text(state, mgr, stats)
    st_txt.truncate(max(10, max_w - 1), overflow="ellipsis")
    line2.append_text(st_txt)

    bar = Text()
    bar.append_text(line1)
    bar.append("\n")
    bar.append_text(line2)
    return bar, 2


def _build_header_panel(mgr, state, stats: dict, theme: str, accent2: str, width: int, spark: str = "") -> "Panel":
    """Compact single-line header: brand + clickable view tabs on left, speed + single mode indicator on right."""
    inner = max(40, width - 4)
    grid = Table.grid(expand=True)
    grid.add_column(justify="left", ratio=1, no_wrap=True)
    grid.add_column(justify="right", no_wrap=True)

    left = Text()
    left.append("◆ OpenDL", style=f"bold {theme}")
    left.append("   " if inner >= 86 else "  ")

    sep = " · " if inner >= 86 else " "
    for idx, v in enumerate(_VIEWS):
        is_cur = (v == state.view)
        lbl = v.title()
        st = f"bold {theme} underline" if is_cur else "grey58"
        left.append_text(pill(lbl, ("tab", v), style=st))
        if idx < len(_VIEWS) - 1:
            left.append(sep, style="grey35")

    spd = float(stats.get("downloading_bytes_per_sec") or 0.0)
    spd_style = f"bold {accent2}" if spd > 0 else "grey62"
    right = Text()
    if spark and inner >= 112:
        right.append(spark + "  ", style=accent2)
    right.append("↓ ", style="grey54")
    right.append(f"{_human(spd)}/s", style=spd_style)
    right.append("  ")
    if mgr.max_concurrent == 1:
        right.append_text(pill("SEQ 1-BY-1", ("key", "s"), style="bold #d29922"))
    else:
        right.append_text(pill(f"conc {mgr.max_concurrent}", ("key", "s"), style="grey62"))

    grid.add_row(left, right)
    return Panel(grid, border_style="grey35", box=box.ROUNDED, padding=(0, 1))


def _build_filter_bar(state, all_jobs: list, accent2: str, pane_width: int) -> "Table | Text":
    """Single-line filter/sort/search bar that NEVER wraps, even with Inspector open."""
    inner = max(36, pane_width - 4)
    if state.filters_collapsed:
        q_txt = f' · /{state.search_query}' if (state.search_query or state.search_mode) else ""
        return Text.assemble(
            pill("▸", ("toolbar_toggle", True), style="bold grey58"),
            (" ", ""),
            (f"Filter: {state.status_filter} · {_SORT_SHORT.get(state.sort_by, state.sort_by)}{q_txt} · [T] expand", "dim"),
        )

    counts = {
        "all": len(all_jobs),
        "active": sum(1 for j in all_jobs if j.status == Status.ACTIVE),
        "queued": sum(1 for j in all_jobs if j.status == Status.QUEUED),
        "paused": sum(1 for j in all_jobs if j.status == Status.PAUSED),
        "failed": sum(1 for j in all_jobs if j.status == Status.FAILED),
        "completed": sum(1 for j in all_jobs if j.status == Status.COMPLETED),
    }

    def _build_left(compact_lbls: bool, sep_s: str) -> "Text":
        t = Text()
        t.append_text(pill("▾", ("toolbar_toggle", True), style="grey54"))
        t.append(" ")
        for i, f in enumerate(_FILTERS, 1):
            cnt = counts[f]
            lbl = _FILTER_SHORT[f] if compact_lbls else f
            sel = state.status_filter == f
            hit_f = ("filter", f)
            num_st = f"dim {accent2}" if sel else "grey42"
            lbl_st = f"bold {accent2} underline" if sel else ("grey70" if cnt > 0 or f == "all" else "grey46")
            cnt_st = f"bold {accent2}" if sel else ("grey62" if cnt > 0 else "grey42")
            t.append(f"{i}", style=hit_style(num_st, hit_f))
            t.append(f" {lbl} ", style=hit_style(lbl_st, hit_f))
            t.append(f"{cnt}", style=hit_style(cnt_st, hit_f))
            if i < len(_FILTERS):
                t.append(sep_s, style="grey35")
        return t

    def _build_right(compact_r: bool) -> "Text":
        r = Text()
        if state.search_mode:
            # While typing, search expands over the sort label
            q_disp = state.search_query
            r.append_text(pill(f"/{q_disp}▌", ("key", "/"), style="bold #d29922"))
            return r
        sort_lbl = _SORT_SHORT.get(state.sort_by, state.sort_by)
        r.append_text(Text.assemble(
            (sort_lbl + " ", hit_style("grey66", ("key", "o"))),
            ("[o]", hit_style(f"dim {accent2}", ("key", "o"))),
        ))
        r.append("  ")
        if state.search_query:
            r.append_text(pill(f"/{state.search_query}", ("key", "/"), style="bold #d29922"))
        else:
            s_lbl = "/" if compact_r else "/ search"
            r.append_text(pill(s_lbl, ("key", "/"), style="grey58"))
        return r

    # Pick the richest representation that fits strictly on ONE line
    left_txt = _build_left(False, " · ")
    right_txt = _build_right(False)
    if len(left_txt.plain) + len(right_txt.plain) + 2 > inner:
        left_txt = _build_left(False, " ")
        right_txt = _build_right(True)
    if len(left_txt.plain) + len(right_txt.plain) + 2 > inner:
        left_txt = _build_left(True, " · ")
        right_txt = _build_right(True)
    if len(left_txt.plain) + len(right_txt.plain) + 2 > inner:
        left_txt = _build_left(True, " ")
        right_txt = _build_right(True)

    # Ensure left never pushes right onto a second line
    avail_left = max(12, inner - len(right_txt.plain) - 2)
    if len(left_txt.plain) > avail_left:
        left_txt.truncate(avail_left, overflow="ellipsis")

    grid = Table.grid(expand=True)
    grid.add_column(justify="left", ratio=1, no_wrap=True)
    grid.add_column(justify="right", no_wrap=True)
    grid.add_row(left_txt, right_txt)
    return grid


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
    tbl.add_column(width=7, style="dim")
    tbl.add_column(ratio=1)
    for i, pct in enumerate(segs[:8], 1):
        tbl.add_row(f"Seg {i}", _bar(pct, width=max(8, bar_w), color=accent2, show_pct=True))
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
    tbl.add_column(width=15, style="dim")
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
                               style="#f85149" if detail else accent2))
    return tbl


def _inspector_overview_rows(sj, state, accent2: str, val_width: int, bar_w: int) -> list[tuple[str, object]]:
    """Build status-aware Inspector rows, hiding meaningless/default fields and middle-truncating long values."""
    st = sj.status.value
    disp_st = _job_display_status(sj)
    st_col = _STATUS_STYLE.get(disp_st, "white")
    sl_val = getattr(sj, "speed_limit", 0) or 0
    rows: list[tuple[str, object]] = []

    rows.append(("File", Text(sj.filename or "-", style="bold white")))

    prio = int(getattr(sj, "priority", 0) or 0)
    prio_lbl = priority_label(prio)
    prio_style = "bold #f0883e" if prio > 0 else ("dim" if prio < 0 else "white")
    q_prio_val = Text.assemble((f"{sj.queue} · ", "grey74"), (prio_lbl, prio_style))

    if st == "active":
        rows.append((
            "Progress",
            Text.assemble(
                _bar(sj.progress, width=bar_w, color=accent2),
                ("  ", ""),
                (f"{_human(sj.downloaded)} / {_human(sj.total) if sj.total else '?'}", "grey74"),
            ),
        ))
        eta = _eta_of(sj)
        spd_txt = f"{_human(sj.speed)}/s" + (f" · ETA {eta}" if eta else "")
        rows.append(("Speed / ETA", Text(spd_txt, style=accent2)))
        if sj.total:
            rows.append(("Size", _human(sj.total)))
        if sl_val:
            rows.append(("Limit", f"{_human(sl_val)}/s"))
        rows.append(("Queue/Prio", q_prio_val))
        rows.append(("Engine", f"{sj.backend} · {sj.protocol} · {getattr(sj, 'connections', 4)} conns"))

    elif st in ("paused", "queued"):
        rows.append(("Status", Text(f"{_STATUS_ICON.get(st, '')} {st}", style=st_col)))
        if sj.progress > 0:
            rows.append((
                "Progress",
                Text.assemble(
                    _bar(sj.progress, width=bar_w, color=st_col),
                    ("  ", ""),
                    (f"{_human(sj.downloaded)} / {_human(sj.total) if sj.total else '?'}", "grey74"),
                ),
            ))
        if sj.total:
            rows.append(("Size", _human(sj.total)))
        rows.append(("Queue/Prio", q_prio_val))
        if sl_val:
            rows.append(("Limit", f"{_human(sl_val)}/s"))

    elif st == "completed":
        if disp_st == "missing":
            rows.append(("Status", Text("! missing on disk (deleted or moved)", style="bold #d29922")))
        size_val = sj.total or sj.downloaded
        if size_val:
            rows.append(("Size", _human(size_val)))
        comp_ts = _format_timestamp(getattr(sj, "finished", None))
        if comp_ts:
            rows.append(("Completed", comp_ts))
        dur = getattr(sj, "duration", None)
        if dur is not None and dur > 0:
            rows.append(("Duration", _format_duration(dur)))
        avg_spd = getattr(sj, "avg_speed", None)
        if avg_spd is not None and avg_spd > 0:
            rows.append(("Avg speed", f"{_human(avg_spd)}/s"))
        # Checksum only if expected or computed
        res = state.checksum_results.get(sj.id)
        if res:
            if res.get("ok"):
                matched = res.get("matched")
                col = "bold #4ea864" if matched is True else ("bold #f85149" if matched is False else f"bold {accent2}")
                mark = "✓ " if matched is True else ("✗ " if matched is False else "")
                digest = str(res.get("checksum") or "")
                short = f"{digest[:8]}…{digest[-6:]}" if len(digest) > 16 else digest
                rows.append(("Checksum", Text(f"{mark}{short}", style=col)))
            else:
                rows.append(("Checksum", Text(f"error: {res.get('error')}", style="bold #f85149")))
        elif getattr(sj, "checksum", None):
            digest = str(sj.checksum)
            short = f"{digest[:8]}…{digest[-6:]}" if len(digest) > 16 else digest
            rows.append(("Checksum", f"{getattr(sj, 'checksum_type', 'sha256')}: {short}"))

    elif st == "failed":
        rows.append(("Status", Text(f"{_STATUS_ICON['failed']} failed", style="bold #f85149")))
        if sj.error:
            rows.append(("Error", Text(str(sj.error), style="bold #f85149")))
        rc = getattr(sj, "retry_count", 0) or 0
        if rc > 0:
            rows.append(("Retries", str(rc)))

    else:  # canceled
        rows.append(("Status", Text(f"{_STATUS_ICON.get(st, '')} {st}", style=st_col)))
        if sj.progress > 0:
            rows.append(("Progress", _bar(sj.progress, width=bar_w, color=st_col)))

    if sj.dest:
        rows.append(("Dest", Text(_truncate_middle(str(sj.dest), val_width), style="dim")))
    if sj.url:
        rows.append(("URL", Text(_truncate_middle(str(sj.url), val_width), style=accent2)))

    return rows


def _inspector_actions_grid(sj, accent2: str) -> "Table":
    """Build status-aware action buttons (only valid actions for the job's current status)."""
    st = sj.status.value
    is_missing = st == "completed" and getattr(sj, "file_missing", False)

    if st == "active":
        btns = [
            _ui_btn("Pause [Space]", ("key", " "), variant="link", accent=accent2),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2),
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]
    elif st == "paused":
        btns = [
            _ui_btn("Resume [Space]", ("key", " "), variant="link", accent=accent2),
            _ui_btn("Download First [!]", ("key", "!"), variant="link", accent=accent2),
            _ui_btn("Priority [P]", ("key", "P"), variant="link", accent=accent2),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2),
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]
    elif st == "queued":
        btns = [
            _ui_btn("Download First [!]", ("key", "!"), variant="link", accent=accent2),
            _ui_btn("Priority [P]", ("key", "P"), variant="link", accent=accent2),
            _ui_btn("Pause [Space]", ("key", " "), variant="link", accent=accent2),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2),
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]
    elif st == "completed" and is_missing:
        btns = [
            _ui_btn("Re-download [R]", ("key", "R"), variant="warn", accent=accent2),
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]
    elif st == "completed":
        btns = [
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]
    else:  # failed | canceled
        btns = [
            _ui_btn("Retry [R]", ("key", "R"), variant="link", accent=accent2),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2),
            _ui_btn("Copy URL [y]", ("inspector_cmd", "copy_url"), variant="link", accent=accent2),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        ]

    acts = Table.grid(padding=(0, 1), expand=False)
    acts.add_column(no_wrap=True)
    acts.add_column(no_wrap=True)
    for i in range(0, len(btns), 2):
        b1 = btns[i]
        b2 = btns[i + 1] if i + 1 < len(btns) else Text("")
        acts.add_row(b1, b2)
    return acts


def _build_inspector_panel(mgr, state, theme: str, accent2: str, width: int, filtered_jobs_fn) -> "Panel":
    insp_focused = (state.focus == "inspector")
    b_style = accent2 if insp_focused else "grey35"
    t_style = f"bold {accent2}" if insp_focused else "grey62"

    if state.view == "queues":
        qs = mgr.list_queues() if hasattr(mgr, "list_queues") else []
        if not qs:
            return Panel(Text("No queues.", style="dim"), title=f"[{t_style}]Queue[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1))
        idx = max(0, min(state.selected_idx, len(qs) - 1))
        q = qs[idx]
        qd = q if isinstance(q, dict) else q.__dict__
        qn = str(qd.get("name", "default"))
        conc = int(qd.get("concurrency", 4))
        sl = int(qd.get("speed_limit", 0))
        qjobs = [j for j in mgr.list() if j.queue == qn]
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=13, style="dim")
        kv.add_column(ratio=1)
        kv.add_row("Queue", Text(qn, style=f"bold {accent2}"))
        kv.add_row("Concurrency", Text(f"{conc} {'(1-by-1)' if conc == 1 else '(parallel)'}", style="#d29922" if conc == 1 else "white"))
        kv.add_row("Priority", str(qd.get("priority", 0)))
        if sl:
            kv.add_row("Speed Limit", _human(sl) + "/s")
        if qd.get("default_dir"):
            kv.add_row("Default Dir", _truncate_middle(str(qd["default_dir"]), max(20, width // 3 - 18)))
        kv.add_row("Jobs", f"{len(qjobs)} ({sum(1 for j in qjobs if j.status == Status.ACTIVE)} active, {sum(1 for j in qjobs if j.status == Status.QUEUED)} queued)")
        if qd.get("on_success"):
            kv.add_row("On Success", str(qd["on_success"]))
        if qd.get("on_stop"):
            kv.add_row("On Stop", str(qd["on_stop"]))
        acts = Text.assemble(
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Toggle Seq [s]", ("key", "s"), variant="link", accent=accent2), ("\n", ""),
            _ui_btn("Pause/Res [Space]", ("key", " "), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        )
        from rich.markup import escape as _esc_markup
        return Panel(Group(kv, Text(""), acts), title=f"[{t_style}]Queue · {_esc_markup(str(qn))}[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1))

    if state.view == "schedules":
        ss = mgr.list_schedules() if hasattr(mgr, "list_schedules") else []
        if not ss:
            return Panel(
                Group(Text("No schedule selected.\n", style="dim"), _ui_btn("+ New Schedule [n]", ("key", "n"), variant="link", accent=accent2)),
                title=f"[{t_style}]Schedule[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1),
            )
        idx = max(0, min(state.selected_idx, len(ss) - 1))
        sd = ss[idx] if isinstance(ss[idx], dict) else ss[idx].to_dict()
        en = bool(sd.get("enabled", True))
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=12, style="dim")
        kv.add_column(ratio=1)
        kv.add_row("ID", str(sd.get("id", ""))[:12])
        kv.add_row("Kind", str(sd.get("kind", "")))
        kv.add_row("Enabled", Text("active" if en else "disabled", style="bold #4ea864" if en else "bold #f85149"))
        kv.add_row("Time / Int", str(sd.get("at") or f"{sd.get('interval_seconds', 0)}s"))
        if sd.get("start") or sd.get("stop"):
            kv.add_row("Window", f"{sd.get('start') or '-'} → {sd.get('stop') or '-'}")
        kv.add_row("Timezone", str(sd.get("tz") or "local"))
        nxt = _next_fire_label(ss[idx])
        if nxt:
            kv.add_row("Next fire", Text(nxt, style=accent2))
        kv.add_row("Target", _truncate_middle(str(sd.get("url") or sd.get("target") or "-"), max(20, width // 3 - 18)))
        acts = Text.assemble(
            _ui_btn("Enable [Space]" if not en else "Disable [Space]", ("key", " "), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Delete [d]", ("key", "d"), variant="danger", accent=accent2),
        )
        return Panel(Group(kv, Text(""), acts), title=f"[{t_style}]Schedule[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1))

    if state.view == "events":
        evs = mgr.store.list_events(100) if hasattr(mgr, "store") else []
        if state.event_filter != "all":
            evs = [e for e in evs if state.event_filter in str(e.get("type", "")).lower()]
        if not evs:
            return Panel(Text("No events matching filter.", style="dim"), title=f"[{t_style}]Event[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1))
        idx = max(0, min(state.selected_idx, len(evs) - 1))
        ev = evs[idx]
        kv = Table.grid(padding=(0, 1), expand=True)
        kv.add_column(width=11, style="dim")
        kv.add_column(ratio=1)
        for k2, v2 in ev.items():
            kv.add_row(str(k2), json.dumps(v2, ensure_ascii=False) if isinstance(v2, (dict, list)) else str(v2))
        return Panel(
            Group(kv, Text(""), _ui_btn("Inspect JSON [Enter]", ("key", "\r"), variant="link", accent=accent2)),
            title=f"[{t_style}]Event[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1),
        )

    # Downloads Inspector
    jobs = filtered_jobs_fn(mgr, state)
    if not jobs:
        return Panel(
            Group(
                Text("No download selected.\n\nPress [a] to add URLs or a batch file.", style="dim"),
                Text(""),
                Text.assemble(
                    _ui_btn("Add [a]", ("key", "a"), variant="link", accent=accent2),
                    ("  ·  ", "grey35"),
                    _ui_btn("Save Folder [f]", ("inspector_cmd", "open_folder_picker"), variant="link", accent=accent2),
                ),
            ),
            title=f"[{t_style}]Inspector[/]", border_style=b_style, box=box.ROUNDED, padding=(1, 1),
        )

    idx = max(0, min(state.selected_idx, len(jobs) - 1))
    sj = jobs[idx]
    insp_w = max(36, width // 3)
    val_w = max(18, insp_w - 17)
    bar_w = max(10, min(14, val_w - 12))

    kv = Table.grid(padding=(0, 1), expand=True)
    kv.add_column(width=11, style="dim", no_wrap=True)
    kv.add_column(ratio=1)
    for k, v in _inspector_overview_rows(sj, state, accent2, val_w, bar_w):
        kv.add_row(k, v)

    acts = _inspector_actions_grid(sj, accent2)

    tabs = Text()
    names = ("overview", "segments", "events")
    for i, name in enumerate(names):
        cur = state.inspector_tab == name
        st_tab = f"bold {accent2} underline" if cur else "grey58"
        tabs.append_text(pill(name.title(), ("inspector_tab", name), style=st_tab))
        if i < len(names) - 1:
            tabs.append(" · ", style="grey35")

    if state.inspector_tab == "segments":
        content = _inspector_segments(sj, bar_w, accent2)
    elif state.inspector_tab == "events":
        content = _inspector_events(mgr, sj, accent2)
    else:
        content = Group(kv, Text(""), acts)

    title_txt = Text(f"Inspector · {sj.id[:8]}", style=t_style)
    return Panel(Group(tabs, Text(""), content), title=title_txt, border_style=b_style, box=box.ROUNDED, padding=(0, 1))


def _build_drop_zone_panel(
    state,
    theme: str,
    accent2: str,
    width: int,
    height: int,
    *,
    is_mode: bool = False,
    is_hover: bool = False,
    top_bar=None,
) -> "Panel":
    """Animated Sea Glass dashed drop-zone frame modeled on the FDM drag-and-drop canvas."""
    inner_w = max(36, width - 6)
    inner_h = max(7, height - (5 if top_bar is not None else 4))
    phase = int(time.time() * (10 if is_hover else 6))
    flashing = time.time() < getattr(state, "drop_flash_until", 0.0)
    pulse_on = (phase % 6) < 3
    if is_hover or flashing:
        hi_col = "bold #3fb950" if pulse_on else "bold #38e8df"
        mid_col = "#2ea043" if pulse_on else "#38e8df"
        dim_col = "#1f5f3a" if pulse_on else "#204e68"
        panel_border = "bold #3fb950" if pulse_on else "#38e8df"
    else:
        hi_col = "#38e8df"
        mid_col = "#8a9bff"
        dim_col = "#364663"
        panel_border = accent2 if is_mode else "grey35"

    def _seg_style(pos: int) -> str:
        if flashing:
            return "bold #3fb950"
        m = (pos - phase) % 10 if is_hover else (pos - phase) % 12
        if is_hover:
            if m in (0, 1, 2, 3):
                return hi_col
            if m in (4, 9):
                return mid_col
            return dim_col
        if m in (0, 1):
            return hi_col
        if m in (2, 11):
            return mid_col
        return dim_col

    top = Text()
    top.append("╭", style=_seg_style(0))
    for i in range(inner_w - 2):
        ch = "━" if is_hover and (i % 4 != 3) else ("─" if (i % 3 != 2) else " ")
        top.append(ch, style=_seg_style(i + 1))
    top.append("╮", style=_seg_style(inner_w - 1))

    bottom = Text()
    perim_bot = inner_w + inner_h
    bottom.append("╰", style=_seg_style(perim_bot + inner_w))
    for i in range(inner_w - 2):
        ch = "━" if is_hover and (i % 4 != 3) else ("─" if (i % 3 != 2) else " ")
        bottom.append(ch, style=_seg_style(perim_bot + inner_w - 1 - i))
    bottom.append("╯", style=_seg_style(perim_bot))

    mid_rows = max(3, inner_h - 2)
    center_r = mid_rows // 2
    lines: list[Text] = [top]

    icon_ch = "⇣" if (phase % 4) < 2 else "↓"
    if is_hover:
        title_str = f"{icon_ch}  Release file or link here to download"
        sub_str = "Drop detected — let go to open New Download"
    else:
        title_str = f"{icon_ch}  Drag-and-drop URL or torrent file"
        sub_str = "Direct links · magnet: · .torrent · .txt batch · local files"
    act_row = Text.assemble(
        pill("  [a] New Download  ", ("key", "a"), style=f"bold #0d1117 on {accent2}"),
        ("   ", ""),
        pill("  [Ctrl+V] Paste  ", ("key", "\x16"), style="bold #e6edf3 on #222933"),
        *(
            [("   ", ""), pill("  [Esc] Back  ", ("key", "\x1b"), style="bold #e6edf3 on #30363d")]
            if is_mode and not is_hover
            else []
        ),
    )

    for r in range(mid_rows):
        row = Text()
        vch = ("┃" if (r % 2 == 0) else "│") if is_hover else ("│" if (r % 2 == 0) else "┆")
        left_st = _seg_style(perim_bot + inner_w + (mid_rows - r))
        right_st = _seg_style(inner_w + r)
        row.append(vch, style=left_st)

        content_w = inner_w - 2
        if r == center_r - 1:
            txt = title_str[:content_w]
            pad_l = max(0, (content_w - len(txt)) // 2)
            pad_r = max(0, content_w - pad_l - len(txt))
            row.append(" " * pad_l)
            row.append(txt[:2], style=hi_col if is_hover else f"bold {accent2}")
            row.append(
                txt[2:],
                style=(hi_col if is_hover else (f"bold {accent2}" if flashing else "bold grey82")),
            )
            row.append(" " * pad_r)
        elif r == center_r + 1 and mid_rows >= 5:
            txt = sub_str[:content_w]
            pad_l = max(0, (content_w - len(txt)) // 2)
            pad_r = max(0, content_w - pad_l - len(txt))
            row.append(" " * pad_l)
            row.append(txt, style=("bold #7ee787" if is_hover else "grey54"))
            row.append(" " * pad_r)
        elif r == center_r + 3 and mid_rows >= 7 and not is_hover:
            plain_len = len(act_row.plain)
            if plain_len <= content_w:
                pad_l = (content_w - plain_len) // 2
                pad_r = content_w - pad_l - plain_len
                row.append(" " * pad_l)
                row.append_text(act_row)
                row.append(" " * pad_r)
            else:
                row.append(" " * content_w)
        else:
            row.append(" " * content_w)

        row.append(vch, style=right_st)
        lines.append(row)

    lines.append(bottom)
    if is_hover:
        title_lbl = "Drop Zone · Release to download!"
        t_style = hi_col
    elif is_mode:
        title_lbl = "Drop Zone · Release file or link anywhere"
        t_style = f"bold {accent2}"
    else:
        title_lbl = "Downloads · 0"
        t_style = f"bold {theme}"
    group_items = [top_bar, *lines] if top_bar is not None else lines
    return Panel(
        Group(*group_items),
        title=f"[{t_style}]{title_lbl}[/]",
        border_style=panel_border,
        box=box.ROUNDED,
        padding=(0, 1),
    )


def build_rich_renderable(
    mgr,
    state,
    *,
    mgr_config_fn,
    filtered_jobs_fn,
    settings_rows_fn,
    term_width: Optional[int] = None,
    term_height: Optional[int] = None,
):
    if not _HAS_RICH:
        raise ImportError(
            'The Rich TUI requires the optional \'tui\' extra: pip install "opendl-cli[tui]"'
        )
    sz = shutil.get_terminal_size((110, 30))
    width = term_width or sz.columns
    height = term_height or sz.lines
    cfg = mgr_config_fn(mgr)
    theme_name = (state.theme_override or cfg.get("tui_theme") or os.environ.get("OPENDL_THEME", "magenta")).lower()
    theme, accent2 = _THEMES.get(theme_name, (theme_name, "cyan"))
    if hasattr(state, "drain_probe_results"):
        state.drain_probe_results(mgr)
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
    footer_bar, footer_lines = _build_footer_bar(state, mgr, stats, accent2, width)
    header_size = 3
    deck_size = max(4, footer_lines + 2)
    hide_deck = (state.modal is not None and height <= 24)
    actual_deck = 0 if hide_deck else deck_size

    panel_wanted = state.inspector_open if state.view == "downloads" else True
    state.wide_term = width >= 106
    is_hover = bool(getattr(state, "drop_hover", False))
    is_drop_mode = bool(getattr(state, "drop_mode", False))
    wide_split = (
        state.wide_term and panel_wanted and state.modal is None
        and not is_drop_mode and not is_hover
        and state.view != "settings"
    )
    state.wide_split = wide_split
    if state.view == "downloads" and not state.inspector_open and state.focus == "inspector":
        state.focus = "list"

    pane_width = max(54, (width * 2) // 3) if wide_split else width
    # Reserve rows inside main panel: panel border (2) + filter bar (1) + table header (2)
    extra_chrome = 5
    visible_rows = max(4, height - header_size - actual_deck - extra_chrome)

    list_focused = (state.focus == "list")
    main_border = accent2 if (list_focused and state.modal is None) else "grey35"
    main_title_style = f"bold {accent2}" if (list_focused and state.modal is None) else "grey62"
    sel_row_bg = "on #222933" if list_focused else "on #171b22"
    sel_marker_style = f"bold {accent2}" if list_focused else "grey58"

    if state.modal is not None:
        is_help = state.modal.kind == "menu_overlay" and state.modal.payload.get("tab") == "help"
        if is_help and width >= 96:
            modal_w = min(width - 4, max(88, int(width * 0.90)))
        else:
            modal_w = min(width - 2, max(64, int(width * 0.78))) if width >= 88 else width
        modal_panel = render_modal_rich(
            state.modal, theme=theme, accent2=accent2, width=modal_w,
            max_height=max(12, height - header_size - actual_deck),
        )
        middle_renderable = Align.center(modal_panel, vertical="middle") if Align is not None else modal_panel

    elif is_drop_mode or is_hover:
        ws_h = max(9, height - header_size - actual_deck)
        middle_renderable = _build_drop_zone_panel(
            state, theme, accent2, width, ws_h, is_mode=True, is_hover=is_hover,
        )

    elif state.view == "queues":
        qs = mgr.list_queues() if hasattr(mgr, "list_queues") else []
        _clamp_scroll(state, len(qs), visible_rows)
        tbar = Text.assemble(
            _ui_btn("New Queue [n]", ("key", "n"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Toggle Seq [s]", ("key", "s"), variant="link", accent=accent2),
        )
        qt = Table(expand=True, header_style="bold grey62", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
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
                Text("▸" if sel else " ", style=hit_style(sel_marker_style, hit_q)),
                Text(str(qd.get("name", "")), style=hit_style("bold white" if sel else "", hit_q)),
                Text(f"{conc}{' [SEQ]' if conc == 1 else ''}", style=hit_style("#d29922" if conc == 1 else "white", ("queue_conc_toggle", idx))),
                Text(str(qd.get("priority", 0)), style=hit_style("", hit_q)),
                Text(_human(sl) + "/s" if sl else "", style=hit_style("grey74", hit_q)),
                Text(str(qd.get("default_dir") or ""), style=hit_style("dim", hit_q)),
                style=sel_row_bg if sel else "",
            )
        middle_renderable = Panel(
            Group(tbar, qt),
            title=f"[{main_title_style}]Queues · {len(qs)}[/]",
            border_style=main_border, box=box.ROUNDED, padding=(0, 1),
        )

    elif state.view == "schedules":
        ss = mgr.list_schedules() if hasattr(mgr, "list_schedules") else []
        _clamp_scroll(state, len(ss), visible_rows)
        tbar = Text.assemble(
            _ui_btn("New Schedule [n]", ("key", "n"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Edit [e]", ("key", "e"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("On/Off [Space]", ("key", " "), variant="link", accent=accent2),
        )
        st_tbl = Table(expand=True, header_style="bold grey62", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
        st_tbl.add_column("", width=2, no_wrap=True)
        st_tbl.add_column("Kind", width=9)
        st_tbl.add_column("At / Int", width=13)
        st_tbl.add_column("Window", width=11)
        st_tbl.add_column("Target / URL", min_width=14, ratio=1)
        st_tbl.add_column("TZ", width=8)
        show_next = width >= 100
        if show_next:
            st_tbl.add_column("Next", width=13, no_wrap=True)
        st_tbl.add_column("On", width=6)
        for idx, s in enumerate(ss[state.scroll_offset:state.scroll_offset + visible_rows], start=state.scroll_offset):
            sel = idx == state.selected_idx
            sd = s if isinstance(s, dict) else s.to_dict()
            at_v = sd.get("at") or (f"{sd.get('interval_seconds')}s" if sd.get("interval_seconds") else "")
            win = f"{sd['start']}-{sd['stop']}" if (sd.get("start") and sd.get("stop")) else ""
            en = bool(sd.get("enabled", True))
            hit_s = ("row", idx)
            st_tbl.add_row(
                Text("▸" if sel else " ", style=hit_style(sel_marker_style, hit_s)),
                Text(str(sd.get("kind", "")), style=hit_style("bold white" if sel else "", hit_s)),
                Text(str(at_v), style=hit_style("", hit_s)),
                Text(win, style=hit_style("dim", hit_s)),
                Text(str(sd.get("url") or sd.get("target") or ""), style=hit_style("", hit_s)),
                Text(str(sd.get("tz", "UTC")), style=hit_style("dim", hit_s)),
                *([Text(_next_fire_label(s), style=hit_style("dim", hit_s))] if show_next else []),
                pill(" on " if en else " off ", ("sched_toggle", idx), style="bold #4ea864" if en else "grey54"),
                style=sel_row_bg if sel else "",
            )
        if not ss:
            st_tbl.add_row("", "", "", "", pill("no schedules — press [n] to create", ("key", "n"), style="dim"), "", *([""] if show_next else []), "")
        middle_renderable = Panel(
            Group(tbar, st_tbl),
            title=f"[{main_title_style}]Schedules · {len(ss)}[/]",
            border_style=main_border, box=box.ROUNDED, padding=(0, 1),
        )

    elif state.view == "events":
        evs = mgr.store.list_events(100) if hasattr(mgr, "store") else []
        if state.event_filter != "all":
            evs = [e for e in evs if state.event_filter in str(e.get("type", "")).lower()]
        _clamp_scroll(state, len(evs), visible_rows)
        tbar = Text.assemble(
            _ui_btn(f"Filter: {state.event_filter} [f]", ("key", "f"), variant="link", accent=accent2), (" · ", "grey35"),
            _ui_btn("Inspect JSON [Enter]", ("key", "\r"), variant="link", accent=accent2),
        )
        et = Table(expand=True, header_style="bold grey62", box=box.SIMPLE, padding=(0, 1), collapse_padding=True)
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
                Text("▸" if sel else " ", style=hit_style(sel_marker_style, hit_e)),
                Text(ts_s, style=hit_style("bold white" if sel else "grey74", hit_e)),
                Text(str(ev.get("type", "")), style=hit_style("bold white" if sel else "", hit_e)),
                Text(str(ev.get("job_id") or "")[:8], style=hit_style("dim", hit_e)),
                Text(str(ev.get("queue") or ""), style=hit_style("dim", hit_e)),
                Text(raw_d[:36], style=hit_style("dim", hit_e)),
                style=sel_row_bg if sel else "",
            )
        middle_renderable = Panel(
            Group(tbar, et),
            title=f"[{main_title_style}]Events · {len(evs)}[/]",
            border_style=main_border, box=box.ROUNDED, padding=(0, 1),
        )

    elif state.view == "settings":
        srows = settings_rows_fn(mgr, state, cfg)
        _clamp_scroll(state, len(srows), visible_rows)
        stbl = Table(expand=True, header_style="bold grey62", box=box.SIMPLE, padding=(0, 2), collapse_padding=True)
        stbl.add_column("", width=2, no_wrap=True)
        stbl.add_column("Setting", width=26, style="bold")
        stbl.add_column("Value", ratio=1)
        stbl.add_column("Controls", width=15, justify="right", no_wrap=True)
        for idx, r in enumerate(srows[state.scroll_offset:state.scroll_offset + visible_rows], start=state.scroll_offset):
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
                    ("Toggle", hit_style("bold #4ea864" if sel else "grey85", act)),
                    ("   ]", hit_style("grey42", act)),
                )
            elif r["key"] == "web_server":
                act = ("setting_act", idx)
                lbl_b = "Stop Web " if state.web_server else "Start Web"
                c_st = "bold #f85149" if state.web_server else "bold #4ea864"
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
                Text("▸" if sel else " ", style=hit_style(sel_marker_style, hit_r)),
                Text(r["label"], style=hit_style("bold #f0f6fc" if sel else "grey85", hit_r)),
                Text(r["val"], style=hit_style(f"bold {accent2}" if sel else "grey74", hit_r)),
                ctrl,
                style=sel_row_bg if sel else "",
            )
        engines = Text(
            f"SQLite auto-save  ·  aria2c={'yes' if cfg.get('aria2c_available') else 'no'}  ·  yt-dlp={'yes' if cfg.get('ytdlp_available') else 'no'}",
            style="dim",
        )
        middle_renderable = Panel(
            Group(stbl, engines),
            title=f"[{main_title_style}]Settings[/]",
            border_style=main_border, box=box.ROUNDED, padding=(0, 2),
        )

    else:
        # Downloads View (Phases 5, 6, 7, 8)
        all_jobs = mgr.list()
        fbar = _build_filter_bar(state, all_jobs, accent2, pane_width)

        # Hide Queue column when everything is in `default` (only 1 queue)
        distinct_queues = {j.queue for j in all_jobs}
        has_multi_queues = len(distinct_queues) > 1 or (len(distinct_queues) == 1 and "default" not in distinct_queues)
        opt_cols, bar_w, file_budget = _choose_download_columns(
            pane_width, state.columns, has_multi_queues, compact_padding=(state.density == "compact"),
        )

        table = Table(
            expand=True,
            header_style="bold grey62",
            box=box.SIMPLE,
            padding=(0, 0) if state.density == "compact" else (0, 1),
            collapse_padding=True,
            pad_edge=False,
            show_lines=False,
        )
        table.add_column("", width=2, no_wrap=True)
        table.add_column("File", ratio=1, min_width=14, overflow="ellipsis", no_wrap=True)
        table.add_column("Status", width=11, no_wrap=True)
        if "progress" in opt_cols:
            table.add_column("Progress", width=bar_w + 6, no_wrap=True)
        if "size" in opt_cols:
            table.add_column("Size", width=8, justify="right", no_wrap=True)
        if "speed" in opt_cols:
            table.add_column("Speed", width=9, justify="right", no_wrap=True)
        if "eta" in opt_cols:
            table.add_column("ETA", width=7, justify="right", no_wrap=True)
        if "queue" in opt_cols:
            table.add_column("Queue", width=10, no_wrap=True)

        missing_n = int(stats.get("missing", 0) or 0)
        if missing_n > 0:
            visible_rows = max(3, visible_rows - 1)
        jobs = filtered_jobs_fn(mgr, state)
        _clamp_scroll(state, len(jobs), visible_rows)

        if not all_jobs and not state.search_query:
            state._empty_drop_visible = True
            ws_h = max(9, height - header_size - actual_deck)
            middle_renderable = _build_drop_zone_panel(
                state, theme, accent2, pane_width, ws_h, is_mode=False, is_hover=is_hover, top_bar=fbar,
            )
        else:
            state._empty_drop_visible = False
            if not jobs:
                table.add_row(
                    "",
                    pill("no matching downloads — press [a] to add or [m] for Menu", ("key", "a"), style="dim"),
                    "",
                    *([""] * len(opt_cols)),
                )
            else:
                window = jobs[state.scroll_offset:state.scroll_offset + visible_rows]
                raw_names = [j.filename or j.url or "" for j in window]
                common_suf = _common_display_suffix(raw_names)

                for offset_i, j in enumerate(window):
                    idx = state.scroll_offset + offset_i
                    sel = idx == state.selected_idx
                    marked = j.id in state.marked
                    mark_glyph = "✓" if marked else ("▸" if sel else " ")
                    disp_st = _job_display_status(j)
                    is_missing = disp_st == "missing"
                    st_style = _STATUS_STYLE.get(disp_st, "white")
                    icon = _STATUS_ICON.get(disp_st, "")
                    prio = int(getattr(j, "priority", 0) or 0)
                    prio_tag = ("▲ ", "bold #f0883e") if prio > 0 else (("▽ ", "grey46") if prio < 0 else None)
                    prefix_len = (2 if prio_tag else 0) + (2 if is_missing else 0)
                    name_budget = max(10, file_budget - prefix_len)
                    fn_disp = _format_filename(j.filename or j.url or "", name_budget, common_suffix=common_suf)

                    is_act = j.status == Status.ACTIVE
                    speed_txt = f"{_human(j.speed)}/s" if (is_act and j.speed and j.speed > 0) else ""
                    size_txt = _human(j.total or j.downloaded) if (j.total or j.downloaded) else ""
                    eta_txt = _eta_of(j) if is_act else ""

                    bar_col = accent2 if disp_st == "active" else st_style
                    if is_missing:
                        row_style = "on #3d2e12" if sel else ("on #2b210e" if not marked else "on #332710")
                    else:
                        row_style = sel_row_bg if sel else ("on #151c26" if marked else "")
                    hit_row = ("row", idx)
                    mark_st = (
                        "bold #4ea864" if marked
                        else ("bold #f5cc66" if (is_missing and sel) else ("bold #d29922" if is_missing else (sel_marker_style if sel else "")))
                    )
                    if is_missing:
                        fn_st = "bold #f5cc66" if sel else "#e3b341"
                        file_parts = []
                        if prio_tag:
                            file_parts.append((prio_tag[0], hit_style(prio_tag[1], hit_row)))
                        file_parts.append(("! ", hit_style("bold #d29922", hit_row)))
                        file_parts.append((fn_disp, hit_style(fn_st, hit_row)))
                        file_cell = Text.assemble(*file_parts)
                        status_cell = pill(" ! missing ", hit_row, style="bold #0d1117 on #d29922")
                    else:
                        fn_st = "bold white" if sel else ("grey58" if disp_st in ("paused", "canceled") else "grey85")
                        if prio_tag:
                            file_cell = Text.assemble(
                                (prio_tag[0], hit_style(prio_tag[1], hit_row)),
                                (fn_disp, hit_style(fn_st, hit_row)),
                            )
                        else:
                            file_cell = Text(fn_disp, style=hit_style(fn_st, hit_row))
                        status_cell = Text(f"{icon} {disp_st}", style=hit_style(st_style, hit_row))

                    cells = [
                        Text(mark_glyph, style=hit_style(mark_st, ("mark_row", idx))),
                        file_cell,
                        status_cell,
                    ]
                    if "progress" in opt_cols:
                        if is_missing:
                            rd_lbl = " [R] re-download " if bar_w >= 12 else " [R] re-dl "
                            cells.append(pill(rd_lbl, ("row_redownload", idx), style="bold #0d1117 on #e3b341"))
                        else:
                            cells.append(_bar(j.progress, width=bar_w, color=bar_col))
                    if "size" in opt_cols:
                        cells.append(Text(size_txt, style=hit_style("#d29922" if is_missing else "grey70", hit_row)))
                    if "speed" in opt_cols:
                        cells.append(Text(speed_txt, style=hit_style(accent2 if is_act else "", hit_row)))
                    if "eta" in opt_cols:
                        cells.append(Text(eta_txt, style=hit_style("grey66", hit_row)))
                    if "queue" in opt_cols:
                        cells.append(Text(str(j.queue), style=hit_style("dim", hit_row)))
                    table.add_row(*cells, style=row_style)

            dl_items: list = [fbar]
            if missing_n > 0:
                plural = "file is" if missing_n == 1 else "files are"
                hint_txt = Text.assemble(
                    (" ! ", "bold #0d1117 on #d29922"),
                    (f" {missing_n} {plural} missing on disk — press ", "#e3b341"),
                    ("[R]", "bold #f5cc66"),
                    (" on a row to re-download · ", "#e3b341"),
                    ("[d]", "bold #f5cc66"),
                    (" remove ", "#e3b341"),
                )
                hint_txt.truncate(max(20, pane_width - 6), overflow="ellipsis")
                dl_items.append(hint_txt)
            dl_items.append(table)

            title_parts = Text()
            title_parts.append(f"Downloads · {len(jobs)}", style=main_title_style)
            subtitle_txt = None
            if len(jobs) > visible_rows:
                lo = state.scroll_offset + 1
                hi = min(len(jobs), state.scroll_offset + visible_rows)
                subtitle_txt = Text(f"{lo}-{hi}/{len(jobs)}", style="dim")

            middle_renderable = Panel(
                Group(*dl_items),
                title=title_parts,
                subtitle=subtitle_txt,
                subtitle_align="right",
                border_style=main_border,
                box=box.ROUNDED,
                padding=(0, 1),
            )

    root = Layout()
    sections = [Layout(header_panel, name="header", size=header_size)]
    if wide_split:
        mid = Layout(name="workspace", ratio=1)
        mid.split_row(
            Layout(middle_renderable, name="main", ratio=2),
            Layout(
                _build_inspector_panel(mgr, state, theme, accent2, width, filtered_jobs_fn),
                name="inspector", ratio=1, minimum_size=36,
            ),
        )
        sections.append(mid)
    else:
        sections.append(Layout(middle_renderable, name="workspace", ratio=1))

    if not hide_deck:
        from rich.markup import escape as _esc_markup
        deck_title = f"[bold {accent2}]▸ {_esc_markup(str(state.toast))}[/]" if (state.toast and time.time() < state.toast_until) else None
        deck_panel = Panel(footer_bar, title=deck_title, border_style="grey35", box=box.ROUNDED, padding=(0, 1))
        sections.append(Layout(deck_panel, name="footer", size=deck_size))

    root.split_column(*sections)
    _update_hitboxes(root, state, width=width, height=height)
    return root
