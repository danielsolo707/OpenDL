"""In-TUI interactive menus, forms, confirmation dialogs, and detail panels."""
from __future__ import annotations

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


def pill(label: str, hit: tuple, style: str = "bold white on grey23") -> "Text | str":
    """Build a styled clickable button pill."""
    if not _HAS_RICH:
        return label
    return Text(label, style=hit_style(style, hit))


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
    if modal.kind == "form" and modal.fields:
        modal.focus_idx = (modal.focus_idx + delta) % len(modal.fields)
        f = modal.fields[modal.focus_idx]
        modal.cursor_pos = len(str(f.value or "")) if f.kind == "text" else 0
    elif modal.kind in ("menu", "confirm") and modal.items:
        modal.focus_idx = (modal.focus_idx + delta) % len(modal.items)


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

    # ---- form ----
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
            base_s = f"bold black on {accent2}" if sel else ""
            num = Text(str(idx + 1) if idx < 9 else " ", style=hit_style(base_s or "dim", ("modal_menu", idx)))
            sec = Text(it.get("cat", ""), style=hit_style(base_s or f"bold {theme}", ("modal_menu", idx)))
            lbl = Text(f"{'▶ ' if sel else '  '}{it['label']}", style=hit_style(base_s or "white", ("modal_menu", idx)))
            hk = Text(it.get("hint", ""), style=hit_style(base_s or "dim", ("modal_menu", idx)))
            tbl.add_row(num, sec, lbl, hk)
        body.append(tbl)
        body.append(Text.assemble(
            ("Click item or ↑↓ Select · Enter Run · 1..9 Quick Pick   ", "dim"),
            pill("  ✕ Esc Close  ", ("modal_cancel", True), style="bold white on grey23"),
        ))

    elif modal.kind == "form":
        tbl = Table(expand=True, show_header=False, box=box.SIMPLE, padding=(0, 1))
        tbl.add_column("Field", width=22, style="bold", no_wrap=True)
        tbl.add_column("Value", ratio=1)
        max_rows = max(4, max_height - (10 if modal.subtitle else 9)) if max_height else None
        s0, s1 = _visible_slice(len(modal.fields), modal.focus_idx, max_rows)
        if s0 > 0:
            body.append(Text(f"↑ {s0} earlier field(s)…", style="dim"))
        for idx in range(s0, s1):
            f = modal.fields[idx]
            active = idx == modal.focus_idx
            hit_f = ("modal_field", idx)
            lbl = Text(("▶ " if active else "  ") + f.label, style=hit_style(f"bold {accent2}" if active else "dim", hit_f))
            if f.kind == "toggle":
                on_s = ("bold black on green" if f.value else "bold white on grey30") if active else ("green" if f.value else "dim")
                val_txt = Text(" [✓ ON ] " if f.value else " [  OFF] ", style=hit_style(on_s, hit_f))
            elif f.kind == "cycle":
                cyc_s = f"bold black on {accent2}" if active else accent2
                val_txt = Text.assemble(
                    (" ◀ ", hit_style(cyc_s, ("modal_field_delta", idx, -1))),
                    (f"{f.value} ▶ ", hit_style(cyc_s, ("modal_field_delta", idx, 1))),
                )
            elif f.kind == "readonly":
                val_txt = Text(str(f.value or "-"), style=hit_style("dim", hit_f))
            else:
                raw = str(f.value or "")
                if active:
                    pos = max(0, min(modal.cursor_pos, len(raw)))
                    val_txt = Text.assemble(
                        (raw[:pos], hit_style("bold white on grey23", hit_f)),
                        ("▌", hit_style(f"bold {accent2} on grey23", hit_f)),
                        (raw[pos:] or (f"  ({f.placeholder})" if not raw and f.placeholder else ""),
                         hit_style("dim on grey23" if not raw else "bold white on grey23", hit_f)),
                    )
                else:
                    val_txt = Text(raw or f.placeholder, style=hit_style("white" if raw else "dim", hit_f))
            tbl.add_row(lbl, val_txt)
        body.append(tbl)
        if s1 < len(modal.fields):
            body.append(Text(f"↓ {len(modal.fields) - s1} more field(s) — Tab/↓ or scroll", style="dim"))
        body.append(Text.assemble(
            pill("  ✓ Submit (Enter)  ", ("modal_submit", True), style="bold black on green"),
            ("   ", ""),
            pill("  ✕ Cancel (Esc)  ", ("modal_cancel", True), style="bold white on grey23"),
            ("    Click field or Tab/↑↓ · Space/←→ Toggle", "dim"),
        ))

    elif modal.kind == "confirm":
        if modal.payload.get("message"):
            body.append(Text(modal.payload["message"]))
        row = Text("\n")
        for idx, btn in enumerate(modal.items):
            sel = idx == modal.focus_idx
            s_str = f"bold black on {btn.get('color', accent2)}" if sel else "bold white on grey23"
            row.append_text(pill(f"  {btn['label']}  ", ("modal_btn", idx), style=s_str))
            row.append("   ")
        body.append(row)
        body.append(Text("\nClick button or ←→ Choose · Enter Confirm · Esc Cancel", style="dim"))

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
                parts.append(pill(lbl, ("modal_detail_btn", b.get("cmd") or "close"), style="bold white on grey23"))
                parts.append(("  ", ""))
        parts.append(pill("  ✕ Esc Close  ", ("modal_cancel", True), style="bold black on " + accent2))
        body.append(Text.assemble(*parts))

    pad = (1, 2) if (max_height is None or max_height >= 22) else (0, 1)
    return Panel(Group(*body), title=f"[bold {theme}] {modal.title} [/]", border_style=accent2, box=box.ROUNDED, padding=pad)
