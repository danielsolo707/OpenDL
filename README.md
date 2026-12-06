# OpenDL

**A modern, zero-dependency core download manager built for terminal users, browser control, and AI agents.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![MCP: 28 Tools](https://img.shields.io/badge/MCP-28%20Tools%20%C2%B7%208%20Resources-38e8df.svg)](#4-mcp-server-ai-agents)
[![Tests: 182](https://img.shields.io/badge/tests-182%20unit%20%26%20regression-34d399.svg)](#testing)
[![CI](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml/badge.svg)](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml)

**OpenDL** unites a **mouse-enabled interactive TUI Control Center**, a scriptable **CLI**, a headless **HTTP JSON daemon with a Dark Sea Glass Web Dashboard**, and a security-hardened **Model Context Protocol (MCP) server** — all powered by a pure Python standard-library core with SQLite WAL persistence and optional `aria2c`, `yt-dlp`, and `qBittorrent` backends.

![OpenDL Architecture](docs/screenshots/architecture.svg)

---

## Screenshots

### Interactive TUI Control Center (Split View + Live Inspector)
![OpenDL TUI Control Center](docs/screenshots/tui-control-center.svg)

### Queues & Bandwidth Pools
![OpenDL TUI Queues](docs/screenshots/tui-queues.svg)

> **Web Dashboard Screenshots:** OpenDL ships with a built-in **Dark Sea Glass Web UI** (`opendl web --port 1700`). To generate fresh live browser PNG screenshots on your machine with Chrome/Chromium, run `python scripts/capture_screenshots.py` (outputs to `docs/screenshots/webui-downloads-dark.png`).

---

## Highlights

- **Dark Sea Glass Web Dashboard** (`opendl web`, `opendl server`)
  - Ergonomic 3-zone desktop layout with **6 swappable Sea Glass themes** (*Abyssal*, *Obsidian Reef*, *Amethyst*, *Volcanic*, *Lunar Slate*, and *Sea Glass Light*), collapsible sidebar with dynamic queue filters, context-aware top toolbar + `⋯` overflow menu, native **Fullscreen** toggle (`F`), and a persistent FDM-style bottom status bar (live speed + sparkline, clickable `! N missing` alert, 1-click `SEQ 1-BY-1` toggle, and Speed Cap selector).
  - Power-user workflow: global `Ctrl+V` URL paste & Drag-and-Drop (links or `.txt` batch files), multi-select checkboxes + `Shift+Click` range select + `Ctrl+A` with a floating **Bulk Action Bar** (Pause, Resume, Low/Normal/High priority, Move Queue, Delete), sortable columns, native **Right-Click Context Menu**, and an instant auto-save **Smart Inspector** (`Overview` + `Job Events` tabs, live segment bars, `Download First` preemption, speed preset chips, and hash verification).
  - Optimized for speed & zero external stalls: system font stacks (instant first paint), single-request `/api/snapshot` polling, idle-pausing `rAF` wave animation, tab-visibility awareness (`visibilitychange`), live **Bearer Token Rotation** (`POST /api/token_rotate`), and full XSS escaping.
- **Interactive Live TUI Control Center** (`opendl` or `opendl tui`)
  - Full-viewport split workspace with live transfer inspector, multi-tab management (**Downloads · Queues · Schedules · Events · Settings**), and keyboard + mouse click/wheel support (Linux/macOS ANSI SGR and native Windows ConPTY/Console).
  - Automatically attaches to a live `opendl web`/`opendl server` daemon via `RemoteMgr`, includes an in-TUI folder picker (`[f]`), sequential 1-by-1 mode (`[s]`), batch URL/file queues (`[a]`), multi-select (`[v]`/`[A]`), checksum verification, and live search (`[/]`).
- **High-Reliability FDM-Style Download Core**
  - Multi-connection HTTP(S) segmented downloads writing to a pre-allocated `.part` file with v2 `.opendl` byte-span metadata — preserves progress across connection-count changes, dynamic work-stealing, CDN redirect URL rotation, and `HTTP 416` range boundaries.
  - Built-in pure-stdlib **SOCKS5 (`ATYP=0x03`) / SOCKS4a / HTTP `CONNECT`** proxy tunneling (`proxy_mode="system"` default with automatic loopback bypass and optional `"direct"` / `"custom"` override).
  - Smart duplicate-URL & existing-file policy (`smart` resume/skip, `resume`, `skip`, `rename`, `overwrite`, `error`) unified across CLI, TUI, Web UI, and MCP on shared `opendl.db`.
  - Token-bucket bandwidth limiting: global, per-queue, per-job, and per-domain (`--domain-limit`).
  - Retry with transient-TLS backoff, mirror failover, atomic file finalization, `Content-Length` truncation verification, checksum verification (`sha256`, `sha1`, `md5`, `sha512`), safe cross-origin redirect header stripping, auto-categorization, and post-processing hooks (archive extraction, webhooks, shell hooks).
- **AI Agent Integration via MCP** (`opendl-mcp` or `opendl mcp`)
  - Shares `opendl.db` by default with CLI/TUI/Web so agent-queued downloads appear immediately across every interface.
  - **28 tools**, **8 resources**, and **4 prompts** over `stdio` or authenticated `streamable-http`.
  - Built-in SSRF protection (strict scheme allowlist, private/loopback/link-local/metadata IP blocking, redirect re-validation), path sandboxing (`--allowed-roots`), embedded-credential blocking, and `--protocol legacy` support for broad client compatibility.
- **Optional Power Backends**
  - Seamlessly delegates torrents/magnet links/FTP/Metalink to `aria2c`, video/audio extraction to `yt-dlp`, or torrents to `qBittorrent`.

---

## Installation

OpenDL's core engine, CLI, and Web Daemon require **only Python 3.10+** (zero third-party dependencies).

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL

# Core CLI + Web Dashboard + basic TUI
pip install -e .

# Recommended full desktop setup (Rich interactive TUI + MCP server + yt-dlp)
pip install -e ".[all]"
```

| Extra | Purpose |
| :--- | :--- |
| `pip install -e ".[tui]"` | Full-viewport Rich TUI Control Center (`rich>=13`) |
| `pip install -e ".[mcp]"` | MCP server for AI agents (`fastmcp>=2`) |
| `pip install -e ".[ytdlp]"` | Video/audio downloads via `yt-dlp` |
| `pip install -e ".[all]"` | TUI + MCP + `yt-dlp` |
| `pip install -e ".[dev]"` | All features + `pytest` |

Optional system binaries on `PATH`:
- **`aria2c`** for BitTorrent (`.torrent` / `magnet:`), Metalink, FTP, and SFTP.
- **`ffmpeg`** / **`gpg`** / **`cosign`** for optional media conversion and signature verification helpers.

Windows note: install **`tzdata`** (`pip install tzdata`) so named IANA timezones work in schedules; without it OpenDL warns once and falls back to UTC.

---

## Quick Start

### 1. Dark Sea Glass Web Dashboard & Daemon

```bash
# Start local daemon + Sea Glass Web UI (http://127.0.0.1:1700/)
opendl web --port 1700

# Headless daemon with explicit bearer token or TLS
opendl server start --port 1700 --token "$TOKEN"
opendl server start --port 1700 --cert cert.pem --key key.pem
opendl server stop --port 1700 --token "$TOKEN"
```

Endpoints bind to `127.0.0.1` by default with `SO_REUSEADDR` enabled, require a bearer token (`0600` file permissions in `opendl.token`), emit `Referrer-Policy: no-referrer`, and support live token rotation via `POST /api/token_rotate`, Prometheus `/metrics`, and remote TUI attachment (`opendl tui --host http://127.0.0.1:1700 --token "$TOKEN"`).

### 2. Terminal UI Control Center

```bash
opendl                       # Launch interactive TUI
opendl -o ~/Downloads        # Launch with explicit download folder
```

| Key / Control | Action |
| :--- | :--- |
| `Mouse Click` / `Wheel` | Click tabs, filters, rows, inspector controls, settings, modals & scroll |
| `Right Click` row | Status-aware job context menu |
| `m` / `F2` / `:` / `Ctrl+K` | Unified Menu (searchable Actions tab + Help tab) |
| `?` / `F1` | Open Menu directly on the Help tab |
| `a` / `f` | Add URL(s) or batch / Save Folder Picker |
| `Space` / `Enter` | Pause or Resume selected / Focus the Inspector panel |
| `s` / `+` / `-` | Toggle Sequential mode (`concurrency=1`) / Adjust concurrency |
| `e` / `c` / `d` / `R` / `y` | Edit / Cancel / Delete (Keep or Purge) / Retry or Re-download missing / Copy full URL |
| `P` / `<` `>` / `!` | Cycle or adjust priority (`Low / Normal / High`) / Download First (preempt) |
| `v` / `V` / `A` | Mark / Visual range select / Select all filtered |
| `i` / `I` | Cycle Inspector tab / Show or hide the Inspector panel (`Esc` back to list) |
| `T` | Collapse or expand the Downloads filter bar |
| `Ctrl+V` | Paste clipboard into the focused modal field |
| `/` / `o` / `1..6` | Live search (name, URL, or ID) / Cycle sort order / Filter by status |
| `Tab` / `[` / `]` / `q` | Switch views / Quit |

### 3. Command-Line Interface (CLI)

```bash
# Add downloads or a batch list sequentially
opendl add https://example.com/archive.zip
opendl add --batch urls.txt --sequential --wait

# One-shot fetch with multi-connection, speed cap, and SHA-256 verification
opendl --connections 8 --max-download-limit 5M fetch https://example.com/iso.img --checksum <SHA256>

# Manage queues, schedules, jobs, and logs
opendl ls --json
opendl pause <ID> && opendl resume <ID> && opendl limit <ID> 500K
opendl queue add nightly --concurrency 2 --speed-limit 2M
opendl schedule add --kind daily --at 02:00 --url https://example.com/backup.tar.gz
opendl log -n 20 && opendl metrics
```

### 4. MCP Server (AI Agents)

```bash
# stdio (default for desktop AI clients)
opendl-mcp --root ~/Downloads

# Legacy stdio handshake compatibility (recommended for OpenCode)
opendl-mcp --root ~/Downloads --protocol legacy

# Local HTTP transport with bearer token & root confinement
opendl-mcp --http --port 8000 --token "$OPENDL_MCP_TOKEN" --allowed-roots ~/Downloads
```

Example MCP client configuration (`~/.config/opencode/opencode.json`, Claude Desktop, or Cursor):

```json
{
  "mcpServers": {
    "opendl": {
      "command": "opendl-mcp",
      "args": ["--root", "/path/to/Downloads", "--protocol", "legacy"]
    }
  }
}
```

- **28 Tools**: `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_pause_all`, `opendl_resume_all`, `opendl_cancel_all`, `opendl_refresh`, `opendl_job_edit`, `opendl_rm`, `opendl_purge_completed`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_queue_rm`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_toggle`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version`.
- **8 Resources**: `opendl://version`, `opendl://config`, `opendl://jobs`, `opendl://jobs/{id}`, `opendl://jobs/{id}/file`, `opendl://queues`, `opendl://schedules`, `opendl://events`.
- **4 Prompts**: `download`, `download-and-summarize`, `batch-download`, `check-download`.

---

## Project Structure

```text
OpenDL/
├── docs/screenshots/             # TUI SVG captures & architecture diagram
├── opendl/
│   ├── cli.py                    # Unified CLI entrypoint (`opendl`)
│   ├── core/                     # Pure-stdlib DownloadManager, SQLite WAL store, rate limiter,
│   │                             # scheduler, probe, hooks, categorization
│   ├── engine/                   # Protocol & external CLI engines (http, aria2, ytdlp, qbittorrent)
│   ├── tui/                      # Full-viewport interactive Control Center (app, views, widgets, modals)
│   ├── web/                      # Headless HTTP JSON daemon, Sea Glass dashboard (static assets) & RemoteMgr
│   ├── mcp/                      # FastMCP AI-agent server (28 tools) & SSRF/root-confinement guards
│   └── extras/                   # Mirrors, per-domain auth/rate, post-processing, SSH/Colab helpers
├── scripts/                      # Screenshot & Colab test helpers
├── tests/                        # Unit, integration, regression, MCP, Web & TUI suites
├── CONTRIBUTING.md
├── LICENSE
└── pyproject.toml
```

---

## Security & Safety

- **SSRF & Agent Safety (`opendl/mcp/safety.py`)**: Strictly enforces `http`/`https` schemes (optional `magnet` only with `--allow-torrent`), blocks private, loopback, link-local, and cloud metadata IPs, rejects embedded credentials and `file://` URLs, and re-validates every HTTP redirect hop.
- **Path Confinement**: Filename sanitization (`sanitize_filename`) and symlink-aware path sandbox checks (`safe_output_path` / `is_inside_root`) prevent directory traversal and symlink escapes.
- **Auth & Tokens**: HTTP daemons and MCP HTTP transport default to loopback with `0600` bearer tokens, support live token rotation (`POST /api/token_rotate`), emit `Referrer-Policy: no-referrer`, and strip `Authorization` headers across cross-origin redirects.

---

## Testing

All 182 tests run locally against an embedded Range-capable HTTP server and temporary SQLite databases (no external network required):

```bash
python -m unittest discover -s tests -t . -v
# or
python -m pytest -q
```

---

## License

Released under the [MIT License](LICENSE).
