"""In-TUI interactive menus, forms, confirmation dialogs, and detail panels."""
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
    kind: str  # menu | form | confirm | detail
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


def palette_matches(modal: ModalState) -> list:
    """Return `(global_index, item)` pairs matching the palette query."""
    q = str(modal.payload.get("query") or "").strip().lower()
    out = []
    for i, it in enumerate(modal.items):
        hay = " ".join(str(it.get(k, "")) for k in ("cat", "label", "hint")).lower()
        if not q or q in hay:
            out.append((i, it))
    return out


def handle_modal_key(modal: ModalState, key: str) -> tuple[bool, Optional[str], Optional[dict]]:
    """Process one key inside an active modal.

    Returns: `(keep_open, action_cmd, result_data)`.
    """
    if not key:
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
        if key.isdigit() and key != "0":
            idx = int(key) - 1
            if 0 <= idx < len(modal.items):
                it = modal.items[idx]
                return False, it.get("cmd"), dict(it)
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

    if modal.kind == "palette":
        matches = palette_matches(modal)
        if key == "UP":
            modal.focus_idx = max(0, modal.focus_idx - 1)
        elif key == "DOWN":
            modal.focus_idx = min(max(0, len(matches) - 1), modal.focus_idx + 1)
        elif key in ("\r", "\n"):
            if matches:
                _gi, it = matches[max(0, min(modal.focus_idx, len(matches) - 1))]
                return False, it.get("cmd"), dict(it)
            return False, None, None
        elif key in ("\x7f", "\b"):
            q = str(modal.payload.get("query") or "")
            modal.payload["query"] = q[:-1]
            modal.focus_idx = 0
        elif len(key) == 1 and key.isprintable():
            modal.payload["query"] = str(modal.payload.get("query") or "") + key
            modal.focus_idx = 0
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
        lbl = Text(("▶ " if active else "  ") + f.label, style=hit_style(f"bold {accent2}" if active else "dim", hit_f))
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


def render_modal_rich(
    modal: ModalState,
    theme: str = "magenta",
    accent2: str = "cyan",
    width: int = 80,
    max_height: Optional[int] = None,
):
    body = []
    if modal.subtitle:
        body.append(Text(modal.subtitle, style="dim"))

    if modal.kind == "menu":
        tbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
        tbl.add_column("#", width=4, style="dim", justify="right")
        tbl.add_column("Section", width=10, style="dim", no_wrap=True)
        tbl.add_column("Action", ratio=2)
        tbl.add_column("Key", width=10, justify="right", style="dim")
        max_rows = max(5, max_height - 8) if max_height else None
        s0, s1 = _visible_slice(len(modal.items), modal.focus_idx, max_rows)
        for idx in range(s0, s1):
            it = modal.items[idx]
            sel = idx == modal.focus_idx
            base_s = f"bold #0d1117 on {accent2}" if sel else ""
            num = Text.assemble((str(idx + 1) if idx < 9 else " ", hit_style(base_s or "dim", ("modal_menu", idx))))
            sec = Text.assemble((it.get("cat", ""), hit_style(base_s or f"bold {theme}", ("modal_menu", idx))))
            lbl = Text.assemble((f"{'> ' if sel else '  '}{it['label']}", hit_style(base_s or "white", ("modal_menu", idx))))
            hk = Text.assemble((it.get("hint", ""), hit_style(base_s or "dim", ("modal_menu", idx))))
            tbl.add_row(num, sec, lbl, hk)
        body.append(tbl)
        body.append(Text.assemble(
            ("Click item or Up/Down Select · Enter Run · 1..9 Quick Pick   ", "dim"),
            pill("  Esc Close  ", ("modal_cancel", True), style="bold #e6edf3 on #30363d"),
        ))

    elif modal.kind == "palette":
        q = str(modal.payload.get("query") or "")
        body.append(Text.assemble(
            ("  › ", f"bold {accent2}"),
            (q or "type to filter actions, jobs, views…", ("bold white" if q else "dim")),
            ("▌", f"bold {accent2}"),
        ))
        matches = palette_matches(modal)
        focus = max(0, min(modal.focus_idx, len(matches) - 1)) if matches else 0
        max_rows = max(6, max_height - 7) if max_height else 16
        s0, s1 = _visible_slice(len(matches), focus, max_rows)
        tbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
        tbl.add_column("Group", width=9, style="dim", no_wrap=True)
        tbl.add_column("Action", ratio=1)
        tbl.add_column("Hint", width=8, justify="right", style="dim")
        last_cat = None
        for vis_i in range(s0, s1):
            gi, it = matches[vis_i]
            sel = vis_i == focus
            cat = str(it.get("cat", ""))
            cat_lbl = cat if cat != last_cat else ""
            last_cat = cat
            base = f"bold #0d1117 on {accent2}" if sel else ""
            tbl.add_row(
                Text(cat_lbl, style=hit_style(base or "dim", ("modal_menu", gi))),
                Text(("> " if sel else "  ") + str(it.get("label", "")),
                     style=hit_style(base or "white", ("modal_menu", gi))),
                Text(str(it.get("hint", "")), style=hit_style(base or "dim", ("modal_menu", gi))),
            )
        body.append(tbl if matches else Text("  no matches", style="dim"))
        body.append(Text.assemble(
            ("  ↑↓ select · Enter run · Esc close   ", "dim"),
            pill("  Ctrl+K  ", ("modal_cancel", True), style=f"bold #0d1117 on {accent2}"),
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
        tbl.add_column("Key", width=18, style="dim", no_wrap=True)
        tbl.add_column("Value", ratio=1)
        for k, v in modal.payload.get("rows", []):
            tbl.add_row(str(k), Text(str(v), style="red" if k == "Error" and v not in ("-", "") else "white"))
        body.append(tbl)
        parts = []
        for idx, b in enumerate(modal.items):
            if b.get("hotkey"):
                lbl = f" [{b['hotkey'].strip() or 'Space'}] {b['label']} "
                parts.append(pill(lbl, ("modal_detail_btn", b.get("cmd") or "close"), style="bold #e6edf3 on #30363d"))
                parts.append(("  ", ""))
        parts.append(pill("  Esc Close  ", ("modal_cancel", True), style=f"bold #0d1117 on {accent2}"))
        body.append(Text.assemble(*parts))

    pad = (1, 2) if (max_height is None or max_height >= 22) else (0, 1)
    return Panel(Group(*body), title=f"[bold {theme}] {modal.title} [/]", border_style=accent2, box=box.ROUNDED, padding=pad)
