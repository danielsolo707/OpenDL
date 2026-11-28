# OpenDL

**A modern, zero-dependency core download manager built for terminal users and AI agents.**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![CI](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml/badge.svg)](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml)

**OpenDL** brings together a **mouse-enabled interactive TUI Control Center**, a scriptable **CLI**, a headless **HTTP daemon + live Web Dashboard**, and a security-hardened **Model Context Protocol (MCP) server** — all powered by a pure Python standard-library core with SQLite persistence and optional `aria2c`, `yt-dlp`, and `qBittorrent` backends.

---

## Highlights

- **Interactive Live TUI Control Center** (`opendl` or `opendl tui`)
  - Full-viewport split workspace with live transfer inspector, multi-tab management (**Downloads · Queues · Schedules · Events · Settings**), and keyboard + mouse click/wheel support (Linux/macOS ANSI SGR and native Windows ConPTY/Console).
  - In-TUI folder picker (`[f]` or clickable save pill) with 1-click presets (`Downloads`, `Desktop`, `Documents`, `Project/Downloads`), interactive directory browser, and auto-categorization toggle.
  - Sequential 1-by-1 mode (`[s]`), batch URL/file queues (`[a]`), multi-select (`[v]`/`[A]`), checksum verification, live search (`[/]`), and persisted themes.
- **High-Reliability Download Core**
  - Multi-connection HTTP(S) segmented downloads with automatic resume (`.opendl` + SQLite WAL).
  - Token-bucket bandwidth limiting: global, per-queue, per-job, and per-domain (`--domain-limit`).
  - Retry with backoff, mirror failover, atomic file finalization, `Content-Length` truncation verification, checksum verification (`sha256`, `sha1`, `md5`, `sha512`), and safe cross-origin redirect handling.
  - Auto-categorization (`Video`, `Music`, `Document`, `Archive`, `Program`, `Image`, `Other`) and post-processing hooks (archive extraction, move, rename, webhooks, shell hooks).
- **Web Dashboard & Remote Mode** (`opendl web`, `opendl server`)
  - Token-protected HTTP JSON API + built-in live browser dashboard, optional TLS (`--cert`/`--key`), Prometheus `/metrics`, and remote TUI attachment (`opendl tui --host ... --token ...`).
- **AI Agent Integration via MCP** (`opendl-mcp`)
  - **21 tools**, **8 resources**, and **4 prompts** over `stdio` or authenticated `streamable-http`.
  - Built-in SSRF protection (private/loopback/link-local/metadata IP blocking + redirect re-validation), path sandboxing (`--allowed-roots`), embedded-credential blocking, and `--protocol legacy` support for broad client compatibility (including OpenCode).
- **Optional Power Backends**
  - Seamlessly delegates torrents/magnet links/FTP/Metalink to `aria2c`, video/audio extraction to `yt-dlp`, or torrents to `qBittorrent`.

---

## Installation

OpenDL's core engine and CLI require **only Python 3.10+** (no third-party dependencies).

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL

# Core CLI + basic TUI
pip install -e .

# Recommended full desktop setup (Rich interactive TUI + MCP server + yt-dlp)
pip install -e ".[all]"
```

Optional extras:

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

---

## Quick Start

### 1. Terminal UI Control Center

```bash
opendl                       # Launch interactive TUI
opendl -o ~/Downloads        # Launch with explicit download folder
opendl tui --host http://127.0.0.1:1700 --token "$TOKEN"  # Attach TUI to a running daemon
```

| Key / Control | Action |
| :--- | :--- |
| `Mouse Click` / `Wheel` | Click tabs, filters, rows, inspector controls, settings, modals & scroll |
| `a` | Add URL(s), batch `.txt` file, or toggle sequential 1-by-1 download |
| `f` | Open Save Folder Picker (1-click presets, folder browser, auto-sort toggle) |
| `m` / `F2` | Open Action Menu (`1..9` quick pick) |
| `Space` / `Enter` | Pause or Resume selected / Open Job Details & Checksum Verify |
| `s` / `+` / `-` | Toggle Sequential mode (`concurrency=1`) / Adjust concurrency |
| `e` / `c` / `d` / `R` | Edit / Cancel / Delete (Keep or Purge) / Retry |
| `v` / `A` | Multi-select individual or all filtered downloads |
| `/` / `o` / `1..6` | Live search / Cycle sort order / Filter by status |
| `Tab` / `[` / `]` | Switch between Downloads, Queues, Schedules, Events, Settings |
| `?` / `q` | Toggle Help / Quit |

> **Centralized State Storage:** When run without `--db` or `-o`, OpenDL keeps its SQLite database (`opendl.db`) and daemon token (`opendl.token`) inside the project directory (or `OPENDL_HOME` / `~/.opendl` when installed non-editably), preventing stray `.db` files from scattering across Desktop or Downloads while defaulting download storage to `~/Downloads`.

---

### 2. Command-Line Interface (CLI)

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
opendl log -n 20
opendl metrics
```

Backend & protocol selection:

```bash
opendl --backend aria2 fetch "magnet:?xt=urn:btih:..."
opendl --backend ytdlp fetch "https://example.com/watch?v=..."
opendl --domain-limit example.com=1M --auth example.com=user:pass fetch https://example.com/file.bin
```

---

### 3. Web Dashboard & Headless Daemon

```bash
# Start local daemon + live web UI (http://127.0.0.1:1700/)
opendl web --port 1700

# Headless daemon with explicit bearer token
opendl server start --port 1700 --token "$TOKEN"
opendl server stop --port 1700 --token "$TOKEN"

# Generate SSH tunnel / user service snippets
opendl connect remote-host:8000 --local-port 18000 --ssh-user me
opendl service --port 8000 --root ~/Downloads
```

Endpoints bind to `127.0.0.1` by default, require a bearer token (`0600` file permissions in `opendl.token`), and support TLS (`--cert` / `--key`).

---

### 4. MCP Server (AI Agents)

Run OpenDL as an MCP server over `stdio` or authenticated `streamable-http`:

```bash
# stdio (default for desktop AI clients)
opendl-mcp --root ~/Downloads

# Legacy stdio handshake compatibility (recommended for OpenCode)
opendl-mcp --root ~/Downloads --protocol legacy

# Local HTTP transport with bearer token & root confinement
opendl-mcp --http --port 8000 --token "$OPENDL_MCP_TOKEN" --allowed-roots ~/Downloads
```

Example MCP client configuration (`~/.config/opencode/opencode.json` or Claude/Cursor):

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

- **21 Tools**: `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_refresh`, `opendl_rm`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version`.
- **8 Resources**: `opendl://version`, `opendl://config`, `opendl://jobs`, `opendl://jobs/{id}`, `opendl://jobs/{id}/file`, `opendl://queues`, `opendl://schedules`, `opendl://events`.
- **4 Prompts**: `download`, `download-and-summarize`, `batch-download`, `check-download`.

---

## Architecture

Each component lives cleanly in its own dedicated package:

```text
OpenDL/
├── .github/workflows/ci.yml      # GitHub Actions CI (Python 3.10 / 3.12 / 3.13 + aria2)
├── opendl/
│   ├── cli.py                    # Unified CLI entrypoint (`opendl`)
│   ├── core/                     # Pure-stdlib DownloadManager, SQLite store, rate limiter,
│   │                             # scheduler, probe, URL/filename safety, hooks, categorization
│   ├── engine/                   # Protocol & external CLI engines (http, aria2, ytdlp, qbittorrent)
│   ├── tui/                      # Full-viewport interactive Control Center & modal dialogs
│   ├── web/                      # Headless HTTP JSON daemon, live web dashboard & RemoteMgr client
│   ├── mcp/                      # FastMCP AI-agent server & SSRF/path-confinement guards
│   └── extras/                   # Mirrors, manifests, per-domain auth/rate, post-processing, SSH/Colab
├── scripts/                      # Test automation helpers (Colab runner)
├── tests/                        # Unit, integration, regression, MCP & TUI test suites (140 tests)
├── CONTRIBUTING.md
├── LICENSE
└── pyproject.toml
```

---

## Security & Safety

- **SSRF & Agent Safety (`opendl/mcp/safety.py`)**: Enforces `http`/`https` schemes (optional `magnet` only with `--allow-torrent`), blocks private, loopback, link-local, and cloud metadata IPs, rejects embedded credentials and `file://` URLs, and re-validates every HTTP redirect target. *Residual risk:* because DNS resolution happens before the socket connection, do not expose `--http` MCP endpoints to untrusted networks without network isolation.
- **Path Confinement**: Filename sanitization (`sanitize_filename`) and path sandbox checks (`safe_output_path`) prevent directory traversal and symlink escapes.
- **Auth & Tokens**: HTTP daemons and MCP HTTP transport default to loopback with `0600` bearer tokens and strip `Authorization` headers across cross-origin redirects.

---

## Testing

All tests run locally against an embedded Range-capable HTTP server and temporary SQLite databases (no external network required):

```bash
python -m unittest discover -v
# or
python -m pytest -q
```

---

## License

Released under the [MIT License](LICENSE).
