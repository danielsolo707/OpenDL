"""In-TUI interactive overlays: Unified Menu (Actions + Help), context menus, forms, confirms, details."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    from rich import box
    from rich.console import Group
    from rich.panel import Panel
    from rich.style import Style
    from rich.table import Table
    from rich.text import Text
    _HAS_RICH = True
except Exception:  # noqa
    box = None
    Style = None
    _HAS_RICH = False


# Grouped shortcuts for the Help tab (non-duplicate keys not listed in Actions)
HELP_SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Navigate", [
        ("↑/↓ or j/k", "Move selection up / down"),
        ("PgUp / PgDn", "Jump 10 rows"),
        ("Home / End", "Jump to first / last row"),
        ("Tab / [ / ]", "Switch view tabs"),
        ("Mouse / Wheel", "Click controls & scroll"),
        ("Right Click", "Row context menu"),
    ]),
    ("Edit", [
        ("P / < >", "Priority: Low / Normal / High"),
        ("!", "Download first (start now)"),
        ("c", "Cancel selected download(s)"),
        ("y", "Copy full URL to clipboard"),
        ("l", "Edit speed limit & options"),
        ("n", "New Queue / Schedule"),
        ("Ctrl+V", "Paste into focused field"),
    ]),
    ("Select", [
        ("v", "Toggle mark on row"),
        ("V", "Visual range select"),
        ("A", "Select / clear all filtered"),
    ]),
    ("View", [
        ("/", "Live search (name, URL, ID)"),
        ("1..6", "Filter by status"),
        ("o", "Cycle sort order"),
        ("i", "Cycle Inspector tab"),
        ("Enter", "Focus Inspector / details"),
        ("D", "Drop Zone (drag & drop)"),
        ("T", "Collapse / expand filter bar"),
    ]),
    ("Global", [
        ("+ / -", "Adjust max concurrency"),
        ("m / F2 / : / ^K", "Open Menu (Actions tab)"),
        ("? / F1", "Open / close Help tab"),
        ("Esc", "Clear, unfocus, or close"),
        ("q", "Quit OpenDL"),
    ]),
]


def hit_style(style_str: str, hit: tuple):
    """Attach a mouse-hitbox metadata tag to a Rich Style."""
    if Style is None:
        return style_str
    base = Style.parse(style_str) if style_str else Style()
    return base + Style(meta={"hit": hit})


def pill(label: str, hit: tuple, style: str = "bold #e6edf3") -> "Text | str":
    """Build a styled clickable span without setting a container Text.style background."""
    if not _HAS_RICH:
        return label
    return Text.assemble((label, hit_style(style, hit)))


def submit_modal_form(modal: ModalState) -> dict:
    """Collect field values and payload into a form submission dict."""
    data = dict(modal.payload)
    for fld in modal.fields:
        data[fld.key] = fld.value
    return data


@dataclass
class FormField:
    key: str
    label: str
    kind: str = "text"  # text | cycle | toggle | readonly
    value: Any = ""
    options: list = field(default_factory=list)
    placeholder: str = ""


@dataclass
class ModalState:
    kind: str  # menu_overlay | menu | form | dir_picker | confirm | detail
    action_id: str
    title: str
    fields: list[FormField] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    focus_idx: int = 0
    cursor_pos: int = 0
    payload: dict = field(default_factory=dict)
    subtitle: str = ""

    def __post_init__(self):
        if self.kind == "form" and self.fields:
            f = self.fields[0]
            if f.kind == "text":
                self.cursor_pos = len(str(f.value or ""))


def _move_focus(modal: ModalState, delta: int) -> None:
    if modal.kind in ("form", "dir_picker") and modal.fields:
        modal.focus_idx = (modal.focus_idx + delta) % len(modal.fields)
        f = modal.fields[modal.focus_idx]
        modal.cursor_pos = len(str(f.value or "")) if f.kind == "text" else 0
    elif modal.kind in ("menu", "confirm") and modal.items:
        modal.focus_idx = (modal.focus_idx + delta) % len(modal.items)


def menu_matches(modal: ModalState) -> list:
    """Return `(global_index, item)` pairs matching the unified menu search query."""
    q = str(modal.payload.get("query") or "").strip().lower()
    out = []
    for i, it in enumerate(modal.items):
        hay = " ".join(str(it.get(k, "")) for k in ("section", "cat", "label", "state", "hint")).lower()
        if not q or q in hay:
            out.append((i, it))
    return out


# Backwards-compatible alias
palette_matches = menu_matches


def _help_flat_lines(two_col: bool) -> list:
    """Flatten help sections into renderable rows for scrolling."""
    if two_col:
        left_secs = HELP_SECTIONS[:3]   # Navigate, Edit, Select
        right_secs = HELP_SECTIONS[3:]  # View, Global

        def _sec_rows(secs):
            rows = []
            for s_idx, (title, pairs) in enumerate(secs):
                if s_idx > 0:
                    rows.append(("blank", "", ""))
                rows.append(("head", title.upper(), ""))
                for k, d in pairs:
                    rows.append(("item", k, d))
            return rows

        lr = _sec_rows(left_secs)
        rr = _sec_rows(right_secs)
        n = max(len(lr), len(rr))
        out = []
        for i in range(n):
            out.append((
                lr[i] if i < len(lr) else ("blank", "", ""),
                rr[i] if i < len(rr) else ("blank", "", ""),
            ))
        return out
    rows = []
    for s_idx, (title, pairs) in enumerate(HELP_SECTIONS):
        if s_idx > 0:
            rows.append(("blank", "", ""))
        rows.append(("head", title.upper(), ""))
        for k, d in pairs:
            rows.append(("item", k, d))
    return rows


def handle_modal_key(modal: ModalState, key: str) -> tuple[bool, Optional[str], Optional[dict]]:
    """Process one key inside an active modal.

    Returns: `(keep_open, action_cmd, result_data)`.
    """
    if not key:
        return True, None, None

    if modal.kind == "menu_overlay":
        tab = str(modal.payload.get("tab") or "actions")
        q = str(modal.payload.get("query") or "")

        if key == "\x1b":
            if tab == "actions" and q:
                modal.payload["query"] = ""
                modal.focus_idx = 0
                return True, None, None
            return False, None, None

        if key in ("\t", "BACKTAB"):
            modal.payload["tab"] = "help" if tab == "actions" else "actions"
            return True, None, None

        if tab == "help":
            if key in ("?", "F1", "q"):
                return False, None, None
            if key in ("LEFT", "RIGHT", "h", "l"):
                modal.payload["tab"] = "actions"
                return True, None, None
            scroll = int(modal.payload.get("help_scroll") or 0)
            if key in ("UP", "k"):
                modal.payload["help_scroll"] = max(0, scroll - 1)
            elif key in ("DOWN", "j"):
                modal.payload["help_scroll"] = scroll + 1
            elif key == "PGUP":
                modal.payload["help_scroll"] = max(0, scroll - 6)
            elif key == "PGDN":
                modal.payload["help_scroll"] = scroll + 6
            elif key == "HOME":
                modal.payload["help_scroll"] = 0
            return True, None, None

        # ---- Actions tab (search focused) ----
        matches = menu_matches(modal)
        if key == "UP":
            if matches:
                modal.focus_idx = (modal.focus_idx - 1) % len(matches)
            return True, None, None
        if key == "DOWN":
            if matches:
                modal.focus_idx = (modal.focus_idx + 1) % len(matches)
            return True, None, None
        if key == "PGUP":
            modal.focus_idx = max(0, modal.focus_idx - 6)
            return True, None, None
        if key == "PGDN" and matches:
            modal.focus_idx = min(len(matches) - 1, modal.focus_idx + 6)
            return True, None, None
        if key in ("LEFT", "RIGHT") and not q:
            modal.payload["tab"] = "help"
            return True, None, None
        if key == "?" and not q:
            modal.payload["tab"] = "help"
            return True, None, None
        if key == "F1":
            modal.payload["tab"] = "help"
            return True, None, None
        if key in ("\r", "\n"):
            if matches:
                _gi, it = matches[max(0, min(modal.focus_idx, len(matches) - 1))]
                return False, it.get("cmd"), dict(it)
            return True, None, None
        if key in ("\x7f", "\b"):
            modal.payload["query"] = q[:-1]
            modal.focus_idx = 0
            return True, None, None
        if key == "\x15":  # Ctrl+U clears search
            modal.payload["query"] = ""
            modal.focus_idx = 0
            return True, None, None
        if len(key) == 1 and key.isprintable():
            modal.payload["query"] = q + key
            modal.focus_idx = 0
            return True, None, None
        return True, None, None

    if key == "\x1b":
        return False, None, None

    if modal.kind == "menu":
        if key in ("UP", "k"):
            _move_focus(modal, -1)
            return True, None, None
        if key in ("DOWN", "j"):
            _move_focus(modal, 1)
            return True, None, None
        if key in ("\r", "\n", " "):
            if modal.items:
                it = modal.items[modal.focus_idx]
                return False, it.get("cmd"), dict(it)
            return False, None, None
        if key.lower() in ("q", "m"):
            return False, None, None
        return True, None, None

    if modal.kind == "confirm":
        if key in ("LEFT", "h", "UP", "k"):
            _move_focus(modal, -1)
            return True, None, None
        if key in ("RIGHT", "l", "DOWN", "j", "\t"):
            _move_focus(modal, 1)
            return True, None, None
        if key in ("\r", "\n", " "):
            if modal.items:
                btn = modal.items[modal.focus_idx]
                return False, btn.get("cmd"), dict(modal.payload)
            return False, None, None
        if key.lower() == "n":
            return False, None, None
        if key.lower() == "y" and modal.items:
            return False, modal.items[0].get("cmd"), dict(modal.payload)
        return True, None, None

    if modal.kind == "detail":
        if key in ("\r", "\n", "q"):
            return False, None, None
        for btn in modal.items:
            if btn.get("hotkey") and key == btn["hotkey"]:
                return False, btn.get("cmd"), dict(modal.payload)
        return True, None, None

    # ---- form / dir_picker ----
    if modal.kind == "dir_picker":
        if key == "PGUP":
            modal.payload["browse_idx"] = max(0, int(modal.payload.get("browse_idx", 0)) - 5)
            return True, None, None
        if key == "PGDN" and modal.items:
            modal.payload["browse_idx"] = min(len(modal.items) - 1, int(modal.payload.get("browse_idx", 0)) + 5)
            return True, None, None

    if not modal.fields:
        if key in ("\r", "\n"):
            return False, modal.action_id, dict(modal.payload)
        return True, None, None

    f = modal.fields[modal.focus_idx]
    if key in ("UP", "BACKTAB"):
        _move_focus(modal, -1)
        return True, None, None
    if key in ("DOWN", "\t"):
        _move_focus(modal, 1)
        return True, None, None
    if key in ("\r", "\n", "\x13"):  # Enter or Ctrl+S submits form
        return False, modal.action_id, submit_modal_form(modal)

    if f.kind == "toggle":
        if key in (" ", "LEFT", "RIGHT", "h", "l"):
            f.value = not bool(f.value)
        return True, None, None

    if f.kind == "cycle":
        if f.options:
            cur = f.options.index(f.value) if f.value in f.options else 0
            if key in ("RIGHT", " ", "l"):
                f.value = f.options[(cur + 1) % len(f.options)]
            elif key in ("LEFT", "h"):
                f.value = f.options[(cur - 1) % len(f.options)]
        return True, None, None

    if f.kind == "text":
        s = str(f.value or "")
        pos = max(0, min(modal.cursor_pos, len(s)))
        if key == "LEFT":
            modal.cursor_pos = max(0, pos - 1)
        elif key == "RIGHT":
            modal.cursor_pos = min(len(s), pos + 1)
        elif key == "HOME":
            modal.cursor_pos = 0
        elif key == "END":
            modal.cursor_pos = len(s)
        elif key in ("\x7f", "\b"):
            if pos > 0:
                f.value = s[:pos - 1] + s[pos:]
                modal.cursor_pos = pos - 1
        elif key == "DEL":
            if pos < len(s):
                f.value = s[:pos] + s[pos + 1:]
        elif key == "\x15":  # Ctrl+U clears field
            f.value = ""
            modal.cursor_pos = 0
        elif len(key) == 1 and key.isprintable():
            f.value = s[:pos] + key + s[pos:]
            modal.cursor_pos = pos + 1
    return True, None, None


def _visible_slice(total: int, focus_idx: int, max_rows: Optional[int]) -> tuple[int, int]:
    if not max_rows or total <= max_rows:
        return 0, total
    half = max_rows // 2
    start = max(0, min(focus_idx - half, total - max_rows))
    return start, start + max_rows


def _render_form_fields_table(modal: ModalState, accent2: str, max_height: Optional[int], body: list, reserve_rows: int = 9) -> None:
    tbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
    tbl.add_column("Field", width=22, style="bold", no_wrap=True)
    tbl.add_column("Value", ratio=1)
    max_rows = max(4, max_height - reserve_rows) if max_height else None
    s0, s1 = _visible_slice(len(modal.fields), modal.focus_idx, max_rows)
    if s0 > 0:
        body.append(Text(f"↑ {s0} earlier field(s)…", style="dim"))
    for idx in range(s0, s1):
        f = modal.fields[idx]
        active = idx == modal.focus_idx
        hit_f = ("modal_field", idx)
        lbl = Text(("▸ " if active else "  ") + f.label, style=hit_style(f"bold {accent2}" if active else "dim", hit_f))
        if f.kind == "toggle":
            on_s = ("bold #0d1117 on #3fb950" if f.value else "bold #e6edf3 on #30363d") if active else ("#3fb950" if f.value else "dim")
            val_txt = pill(" [ON ] " if f.value else " [OFF] ", hit_f, style=on_s)
        elif f.kind == "cycle":
            cyc_s = f"bold #0d1117 on {accent2}" if active else accent2
            val_txt = Text.assemble(
                (" < ", hit_style(cyc_s, ("modal_field_delta", idx, -1))),
                (f"{f.value} > ", hit_style(cyc_s, ("modal_field_delta", idx, 1))),
            )
        elif f.kind == "readonly":
            val_txt = Text(str(f.value or "-"), style=hit_style("dim", hit_f))
        else:
            raw = str(f.value or "")
            if active:
                pos = max(0, min(modal.cursor_pos, len(raw)))
                val_txt = Text.assemble(
                    (raw[:pos], hit_style("bold #f0f6fc on #21262d", hit_f)),
                    ("▌", hit_style(f"bold {accent2} on #21262d", hit_f)),
                    (raw[pos:] or (f"  ({f.placeholder})" if not raw and f.placeholder else ""),
                     hit_style("grey54 on #21262d" if not raw else "bold #f0f6fc on #21262d", hit_f)),
                )
            else:
                val_txt = Text.assemble((raw or f.placeholder, hit_style("white" if raw else "dim", hit_f)))
        tbl.add_row(lbl, val_txt)
    body.append(tbl)
    if s1 < len(modal.fields):
        body.append(Text(f"↓ {len(modal.fields) - s1} more field(s) — Tab/↓ or scroll", style="dim"))


def _render_unified_menu(
    modal: ModalState,
    theme: str,
    accent2: str,
    width: int,
    max_height: Optional[int],
    panel_style: str = "#eaf0ff on #161e34",
):
    tab = str(modal.payload.get("tab") or "actions")
    body = []

    # Top tabs: Actions | Help
    tab_bar = Text("  ")
    for idx, (t_id, t_lbl) in enumerate((("actions", "Actions"), ("help", "Help"))):
        cur = tab == t_id
        st = f"bold {theme} underline" if cur else "grey58"
        tab_bar.append_text(pill(f" {t_lbl} ", ("modal_tab", t_id), style=st))
        if idx == 0:
            tab_bar.append("    ")
    body.append(tab_bar)
    body.append(Text(""))

    if tab == "actions":
        q = str(modal.payload.get("query") or "")
        body.append(Text.assemble(
            ("  ›  ", f"bold {accent2}"),
            (q if q else "search actions…", "bold white" if q else "dim"),
            ("▌", f"bold {accent2}"),
        ))
        body.append(Text(""))

        matches = menu_matches(modal)
        if not matches:
            body.append(Text("  no matching actions", style="dim"))
        else:
            focus = max(0, min(modal.focus_idx, len(matches) - 1))
            modal.focus_idx = focus

            # Build display rows with dim section headings (no repeated category column)
            display_rows: list[tuple[str, Any]] = []
            last_sec = None
            focus_disp_idx = 0
            for vis_i, (gi, it) in enumerate(matches):
                sec = str(it.get("section") or it.get("cat") or "").upper()
                if sec and sec != last_sec:
                    if last_sec is not None:
                        display_rows.append(("spacer", None))
                    display_rows.append(("section", sec))
                    last_sec = sec
                if vis_i == focus:
                    focus_disp_idx = len(display_rows)
                display_rows.append(("item", (vis_i, gi, it)))

            avail_rows = max(6, (max_height - 9) if max_height else 18)
            s0, s1 = _visible_slice(len(display_rows), focus_disp_idx, avail_rows)

            tbl = Table.grid(expand=True, padding=(0, 1))
            tbl.add_column("Label", ratio=1, no_wrap=True)
            tbl.add_column("State", justify="right", no_wrap=True)
            tbl.add_column("Key", justify="right", width=7, no_wrap=True)

            for row_kind, payload in display_rows[s0:s1]:
                if row_kind == "spacer":
                    tbl.add_row("", "", "")
                elif row_kind == "section":
                    tbl.add_row(Text(f"  {payload}", style="bold grey54"), "", "")
                else:
                    vis_i, gi, it = payload
                    sel = vis_i == focus
                    hit_m = ("modal_menu", gi)
                    row_bg = "on #222933" if sel else ""
                    marker = "▸ " if sel else "  "
                    lbl_style = f"bold white {row_bg}".strip() if sel else "grey85"
                    st_val = str(it.get("state") or "")
                    st_style = (f"bold {accent2} {row_bg}".strip() if sel else (accent2 if st_val == "on" else "dim"))
                    key_val = str(it.get("hint") or "")
                    key_style = f"bold {accent2} {row_bg}".strip() if sel else "grey58"
                    tbl.add_row(
                        Text.assemble(
                            (f"  {marker}", hit_style(f"bold {accent2} {row_bg}".strip() if sel else "", hit_m)),
                            (str(it.get("label", "")), hit_style(lbl_style, hit_m)),
                        ),
                        Text(st_val, style=hit_style(st_style, hit_m)),
                        Text(key_val, style=hit_style(key_style, hit_m)),
                        style=row_bg,
                    )
            body.append(tbl)
            if s0 > 0 or s1 < len(display_rows):
                body.append(Text(f"  Showing {s0 + 1}-{s1} of {len(display_rows)} lines (↑↓ / scroll)", style="dim"))

        body.append(Text(""))
        body.append(Text("  ↑↓ select · Enter run · ←→ tab · Esc close", style="dim"))
    else:
        # Help tab: two columns when wide, single column when narrow, scrollable
        two_col = width >= 84
        flat = _help_flat_lines(two_col)
        avail_rows = max(6, (max_height - 8) if max_height else 20)
        max_scroll = max(0, len(flat) - avail_rows)
        scroll = max(0, min(int(modal.payload.get("help_scroll") or 0), max_scroll))
        modal.payload["help_scroll"] = scroll
        window = flat[scroll:scroll + avail_rows]

        if two_col:
            ht = Table.grid(expand=True, padding=(0, 1))
            ht.add_column("K1", width=18, no_wrap=True)
            ht.add_column("D1", ratio=1)
            ht.add_column("Gap", width=1, no_wrap=True)
            ht.add_column("K2", width=17, no_wrap=True)
            ht.add_column("D2", ratio=1)
            for left_r, right_r in window:
                lk, la, lb = left_r
                rk, ra, rb = right_r
                c1 = Text(f"  {la}", style="bold grey54") if lk == "head" else Text(f"  {la}", style=f"bold {accent2}") if lk == "item" else Text("")
                c2 = Text(lb, style="dim") if lk == "item" else Text("")
                c3 = Text(ra, style="bold grey54") if rk == "head" else Text(ra, style=f"bold {accent2}") if rk == "item" else Text("")
                c4 = Text(rb, style="dim") if rk == "item" else Text("")
                ht.add_row(c1, c2, "", c3, c4)
            body.append(ht)
        else:
            ht = Table.grid(expand=True, padding=(0, 1))
            ht.add_column("K", width=21, no_wrap=True)
            ht.add_column("D", ratio=1)
            for kind, a, b in window:
                if kind == "head":
                    ht.add_row(Text(f"  {a}", style="bold grey54"), "")
                elif kind == "item":
                    ht.add_row(Text(f"  {a}", style=f"bold {accent2}"), Text(b, style="dim"))
                else:
                    ht.add_row("", "")
            body.append(ht)

        if max_scroll > 0:
            body.append(Text(f"  ↑↓ / PgUp PgDn scroll ({scroll + 1}-{scroll + len(window)}/{len(flat)}) · ←→ tab · Esc / ? close", style="dim"))
        else:
            body.append(Text(""))
            body.append(Text("  ←→ tab · Esc / ? close", style="dim"))

    pad = (1, 1) if (max_height is None or max_height >= 24) else (0, 1)
    return Panel(
        Group(*body),
        title=f"[bold {theme}] Menu [/]",
        border_style=accent2,
        style=panel_style,
        box=box.ROUNDED,
        padding=pad,
    )


def render_modal_rich(
    modal: ModalState,
    theme: str = "#8a9bff",
    accent2: str = "#38e8df",
    width: int = 80,
    max_height: Optional[int] = None,
    panel_style: str = "#eaf0ff on #161e34",
):
    if not _HAS_RICH:
        raise ImportError(
            'The Rich TUI requires the optional \'tui\' extra: pip install "opendl-cli[tui]"'
        )
    if modal.kind == "menu_overlay":
        return _render_unified_menu(
            modal, theme=theme, accent2=accent2, width=width, max_height=max_height, panel_style=panel_style
        )

    body = []
    if modal.subtitle:
        body.append(Text(modal.subtitle, style="dim"))

    if modal.kind == "menu":
        tbl = Table.grid(expand=True, padding=(0, 1))
        tbl.add_column("Action", ratio=1, no_wrap=True)
        tbl.add_column("State", justify="right", no_wrap=True)
        tbl.add_column("Key", width=8, justify="right", no_wrap=True)
        max_rows = max(5, max_height - 8) if max_height else None
        s0, s1 = _visible_slice(len(modal.items), modal.focus_idx, max_rows)
        for idx in range(s0, s1):
            it = modal.items[idx]
            sel = idx == modal.focus_idx
            hit_m = ("modal_menu", idx)
            row_bg = "on #222933" if sel else ""
            marker = "▸ " if sel else "  "
            lbl = Text.assemble(
                (marker, hit_style(f"bold {accent2} {row_bg}".strip() if sel else "", hit_m)),
                (str(it["label"]), hit_style(f"bold white {row_bg}".strip() if sel else "grey85", hit_m)),
            )
            st_v = Text(str(it.get("state", "")), style=hit_style(f"bold {accent2}" if sel else "dim", hit_m))
            hk = Text(str(it.get("hint", "")), style=hit_style(f"bold {accent2}" if sel else "dim", hit_m))
            tbl.add_row(lbl, st_v, hk, style=row_bg)
        body.append(tbl)
        body.append(Text(""))
        body.append(Text.assemble(
            ("↑↓ select · Enter run · ", "dim"),
            pill(" Esc close ", ("modal_cancel", True), style="dim"),
        ))

    elif modal.kind == "dir_picker":
        presets = modal.payload.get("presets") or []
        cur_raw = str(modal.fields[0].value or "") if modal.fields else ""
        try:
            cur_abs = os.path.normcase(os.path.abspath(os.path.expanduser(cur_raw))) if cur_raw.strip() else ""
        except Exception:
            cur_abs = cur_raw
        p_txt = Text()
        max_w = max(36, width - 8)
        cur_w = 0
        for idx, p in enumerate(presets):
            lbl = f" {p['label']} "
            try:
                is_cur = cur_abs == os.path.normcase(os.path.abspath(p["path"]))
            except Exception:
                is_cur = False
            st = "bold #0d1117 on #3fb950" if is_cur else f"bold #0d1117 on {accent2}"
            need = len(lbl) + (2 if cur_w > 0 else 0)
            if cur_w > 0 and cur_w + need > max_w:
                p_txt.append("\n")
                cur_w = 0
            elif cur_w > 0:
                p_txt.append("  ")
                cur_w += 2
            p_txt.append_text(pill(lbl, ("modal_preset", idx), style=st))
            cur_w += len(lbl)
        if presets:
            body.append(Text("Quick Presets (1-click apply):", style="bold dim"))
            body.append(p_txt)

        _render_form_fields_table(modal, accent2, None, body)

        browse_dir = str(modal.payload.get("browse_dir") or "")
        body.append(Text(f"Browse Folders ({browse_dir}):", style=f"bold {theme}"))
        dtbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
        dtbl.add_column("Folder", ratio=1)
        dtbl.add_column("Action", width=10, justify="right", style="dim")
        max_dirs = max(3, (max_height - 15) if max_height else 7)
        bidx = max(0, min(int(modal.payload.get("browse_idx", 0)), max(0, len(modal.items) - 1)))
        d0, d1 = _visible_slice(len(modal.items), bidx, max_dirs)
        for idx in range(d0, d1):
            it = modal.items[idx]
            hit_d = ("modal_browse_dir", idx)
            hint = "go up" if it.get("kind") == "up" else "open"
            dtbl.add_row(
                Text.assemble((str(it.get("label", "")), hit_style("white", hit_d))),
                Text.assemble((hint, hit_style("dim", hit_d))),
            )
        if not modal.items:
            dtbl.add_row(Text("(no subfolders)", style="dim"), "")
        body.append(dtbl)
        if len(modal.items) > (d1 - d0):
            body.append(Text(f"Showing {d0 + 1}-{d1} of {len(modal.items)} folders (scroll wheel / PgUp / PgDn)", style="dim"))
        body.append(Text.assemble(
            pill("  Save This Folder (Enter)  ", ("modal_submit", True), style="bold #0d1117 on #3fb950"),
            ("   ", ""),
            pill("  Cancel (Esc)  ", ("modal_cancel", True), style="bold #e6edf3 on #30363d"),
        ))

    elif modal.kind == "form" and modal.action_id == "submit_drop_download":
        badge = str(modal.payload.get("badge") or "URL")
        src_disp = str(modal.payload.get("source_display") or "")
        head = Text()
        head.append(f" {badge} ", style=f"bold #0d1117 on {accent2}")
        if src_disp:
            head.append("  ")
            max_src = max(24, width - len(badge) - 14)
            head.append(src_disp if len(src_disp) <= max_src else src_disp[:max_src - 1] + "…", style="grey78")
        body.append(head)
        body.append(Text(""))

        _render_form_fields_table(modal, accent2, max_height, body, reserve_rows=14)

        dup = modal.payload.get("duplicate") or {}
        if dup.get("exists"):
            dkind = str(dup.get("kind") or "file_exists")
            dfn = str(dup.get("filename") or "this file")
            sug = str(dup.get("suggested_name") or "")
            ex_sz = int(dup.get("existing_size") or 0)
            sz_tag = f" ({modal.payload.get('dup_size_str')})" if ex_sz > 0 and modal.payload.get("dup_size_str") else ""
            if dkind == "active":
                dmsg = f"⚠ Already downloading: {dfn} ({dup.get('status', 'active')})"
            elif dkind == "incomplete":
                dmsg = f"⚠ Incomplete download exists: {dfn} ({dup.get('status', 'paused')})"
            else:
                dmsg = f"⚠ File already exists: {dfn}{sz_tag}"
                if sug:
                    dmsg += f"  →  copy: {sug}"
            body.append(Text(dmsg, style="bold #fbbf24"))

        size_line = str(modal.payload.get("size_line") or "")
        if size_line:
            body.append(Text(size_line, style="dim"))

        dup_choice = ""
        for fld in modal.fields:
            if fld.key == "on_duplicate":
                dup_choice = str(fld.value or "")
        if dup.get("exists") and dup_choice == "overwrite":
            btn_lbl = "  Overwrite (Enter)  "
            btn_st = "bold #0d1117 on #fbbf24"
        elif dup.get("exists") and dup_choice == "resume":
            btn_lbl = "  Resume (Enter)  "
            btn_st = "bold #0d1117 on #38e8df"
        elif dup.get("exists") and dup_choice == "rename":
            btn_lbl = "  Download Copy (Enter)  "
            btn_st = "bold #0d1117 on #3fb950"
        else:
            btn_lbl = "  Download (Enter)  "
            btn_st = "bold #0d1117 on #3fb950"

        body.append(Text(""))
        body.append(Text.assemble(
            pill(btn_lbl, ("modal_submit", True), style=btn_st),
            ("   ", ""),
            pill("  Browse Folder  ", ("modal_browse_native", True), style="bold #e6edf3 on #222933"),
            ("   ", ""),
            pill("  Cancel (Esc)  ", ("modal_cancel", True), style="bold #e6edf3 on #30363d"),
        ))

    elif modal.kind == "form":
        _render_form_fields_table(modal, accent2, max_height, body, reserve_rows=10 if modal.subtitle else 9)
        body.append(Text.assemble(
            pill("  Submit (Enter)  ", ("modal_submit", True), style="bold #0d1117 on #3fb950"),
            ("   ", ""),
            pill("  Cancel (Esc)  ", ("modal_cancel", True), style="bold #e6edf3 on #30363d"),
            ("    Click field or Tab/Up/Down · Space Toggle", "dim"),
        ))

    elif modal.kind == "confirm":
        if modal.payload.get("message"):
            body.append(Text(modal.payload["message"]))
        row = Text("\n")
        for idx, btn in enumerate(modal.items):
            sel = idx == modal.focus_idx
            c = btn.get("color", accent2)
            s_str = ("bold #ffffff on #da3633" if c == "red" else f"bold #0d1117 on {c}") if sel else "bold #e6edf3 on #30363d"
            row.append_text(pill(f"  {btn['label']}  ", ("modal_btn", idx), style=s_str))
            row.append("   ")
        body.append(row)
        body.append(Text("\nClick button or Left/Right Choose · Enter Confirm · Esc Cancel", style="dim"))

    elif modal.kind == "detail":
        tbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
        tbl.add_column("Key", width=16, style="dim", no_wrap=True)
        tbl.add_column("Value", ratio=1)
        for k, v in modal.payload.get("rows", []):
            st_val = "bold #f85149" if k == "Error" and v not in ("-", "") else ("#d29922" if "missing" in str(v).lower() and k == "Status" else "white")
            tbl.add_row(str(k), Text(str(v), style=st_val))
        body.append(tbl)
        parts = []
        for b in modal.items:
            if b.get("hotkey"):
                lbl = f" [{b['hotkey'].strip() or 'Space'}] {b['label']} "
                parts.append(pill(lbl, ("modal_detail_btn", b.get("cmd") or "close"), style="bold #e6edf3 on #30363d"))
                parts.append(("  ", ""))
        parts.append(pill("  Esc Close  ", ("modal_cancel", True), style=f"bold #0d1117 on {accent2}"))
        body.append(Text.assemble(*parts))

    from rich.markup import escape as _esc_markup
    pad = (1, 2) if (max_height is None or max_height >= 22) else (0, 1)
    return Panel(
        Group(*body),
        title=f"[bold {theme}] {_esc_markup(str(modal.title))} [/]",
        border_style=accent2,
        style=panel_style,
        box=box.ROUNDED,
        padding=pad,
    )
