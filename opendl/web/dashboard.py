"""Interactive Dark Sea Glass Web Dashboard for OpenDL daemon (zero extra deps). Served at `GET /`.

Sources live in ``opendl/web/static/`` (``dashboard.html``, ``dashboard.css``,
``dashboard.js``) so CSS/JS keep proper tooling and review diffs. They are
inlined at import time to keep the dashboard a single-request, zero-stall page.
"""
from __future__ import annotations

from importlib import resources

_CSS_MARKER = "/*__OPENDL_DASHBOARD_CSS__*/"
_JS_MARKER = "/*__OPENDL_DASHBOARD_JS__*/"


def _static_dir():
    return resources.files(__package__).joinpath("static")


def _asset(name: str) -> str:
    return _static_dir().joinpath(name).read_text(encoding="utf-8")


def _discover_assets(ext: str, *, first: tuple[str, ...] = (), last: tuple[str, ...] = ()) -> list[str]:
    names = sorted(
        entry.name
        for entry in _static_dir().iterdir()
        if entry.name.endswith(ext)
    )
    ordered: list[str] = []
    for n in first:
        if n in names and n not in ordered:
            ordered.append(n)
    for n in names:
        if n not in ordered and n not in last:
            ordered.append(n)
    for n in last:
        if n in names and n not in ordered:
            ordered.append(n)
    return ordered


def render_dashboard(nonce: str | None = None) -> str:
    """Return the dashboard HTML, optionally with a CSP nonce on its script tag."""
    html = _asset("dashboard.html")
    css_bundle = "\n".join(_asset(name) for name in _discover_assets(".css", first=("dashboard.css",)))
    js_bundle = "\n".join(_asset(name) for name in _discover_assets(".js", last=("dashboard.js",)))
    html = html.replace(_CSS_MARKER, css_bundle).replace(_JS_MARKER, js_bundle)
    if nonce:
        html = html.replace("<script>", f'<script nonce="{nonce}">', 1)
    return html


DASHBOARD_HTML = render_dashboard()
