# FAQ

## Is OpenDL a replacement for FDM or IDM?

Not yet for every desktop workflow. OpenDL focuses on reliable downloads for humans and AI agents: CLI, TUI, web dashboard, MCP, queues, resume, and server monitoring. The browser extension is new and should be treated as alpha.

## Why is the PyPI package called `opendl-cli`?

The `opendl` name on PyPI belongs to an unrelated SDK, so OpenDL is published on PyPI as **[`opendl-cli`](https://pypi.org/project/opendl-cli/)**; the installed commands remain **`opendl`** and **`opendl-mcp`**. Install with `pipx install "opendl-cli[all]"` (or `python -m pip install --user "opendl-cli[all]"`).

## How do I sign in to the web dashboard and connect the browser extension?

Run `opendl web` (or start **Local Web Dashboard** in TUI Settings — both use `http://127.0.0.1:1700`): `opendl web` opens the dashboard in your browser and signs in automatically with a single-use pairing link. Once signed in, click **Connect Extension** in the dashboard banner (or **1-Click Connect from Dashboard** in the extension popup) to sync both the URL and token automatically without copy-pasting.

If you ever need the raw token manually, click **Copy** in Dashboard Settings, open **Settings → Daemon Token & Extension** in the TUI, or run `opendl token`. Sessions live in memory, so restarting the daemon asks you to sign in again.

## Why did a download behind a login or Cloudflare fail in OpenDL?

By default, the browser extension requests zero site-cookie permissions for privacy. For login-gated or Cloudflare-protected downloads, open **Extension Options** and enable **Forward site cookies (for logged-in downloads)** — your browser will prompt for the optional `cookies` permission. Forwarded cookies are encrypted at rest in OpenDL's SQLite database, never returned by API/MCP responses, and stripped across cross-origin redirects.

## Why are my downloads not sorted into Movies/Music folders?

Auto-categorization is off by default so files land directly in your selected download folder. Enable it with `--categorize` on a command or the Auto Categorize toggle in TUI/Web settings.

## Why does the daemon token matter so much?

Because it can control downloads and, when exec hooks or external backends are enabled, can lead to command execution as your user. Keep it secret and keep the daemon on loopback unless you understand the risk.

## Does OpenDL phone home?

No. Telemetry is off by default and local-only when explicitly enabled. Update checks happen when you run `opendl update`.

## What should I run when something is broken?

```bash
opendl doctor
opendl status
opendl log -n 50
```

Include the doctor output in bug reports after removing tokens, private URLs, and personal paths you do not want to share.
