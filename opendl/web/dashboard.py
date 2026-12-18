"""Interactive Dark Sea Glass Web Dashboard for OpenDL daemon (zero extra deps). Served at `GET /`.

Sources live in ``opendl/web/static/`` (``dashboard.html``, ``dashboard.css``,
``dashboard.js``) so CSS/JS keep proper tooling and review diffs. They are
inlined at import time to keep the dashboard a single-request, zero-stall page.
"""
from __future__ import annotations

from importlib import resources

_CSS_MARKER = "/*__OPENDL_DASHBOARD_CSS__*/"
_JS_MARKER = "/*__OPENDL_DASHBOARD_JS__*/"


def _asset(name: str) -> str:
    return resources.files(__package__).joinpath("static").joinpath(name).read_text(encoding="utf-8")


def render_dashboard(nonce: str | None = None) -> str:
    """Return the dashboard HTML, optionally with a CSP nonce on its script tag."""
    html = _asset("dashboard.html")
    html = html.replace(_CSS_MARKER, _asset("dashboard.css")).replace(_JS_MARKER, _asset("dashboard.js"))
    if nonce:
        html = html.replace("<script>", f'<script nonce="{nonce}">', 1)
    return html


DASHBOARD_HTML = render_dashboard()
