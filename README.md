# OpenDL

**A download manager for humans and AI agents — MCP server (28 tools), CLI, Dark Sea Glass Web Dashboard, TUI, and browser extension, on a zero-dependency Python core (`0.1.2` early alpha).**

[![Status: Alpha 0.1.2](https://img.shields.io/badge/status-alpha%200.1.2-f59e0b.svg)](https://github.com/danielsolo707/OpenDL/blob/main/CHANGELOG.md)
[![PyPI](https://img.shields.io/pypi/v/opendl-cli.svg)](https://pypi.org/project/opendl-cli/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MITNC-1.0](https://img.shields.io/badge/license-MITNC--1.0-orange.svg)](https://github.com/danielsolo707/OpenDL/blob/main/LICENSE)
[![MCP: 28 Tools](https://img.shields.io/badge/MCP-28%20Tools%20%C2%B7%208%20Resources-38e8df.svg)](#4-mcp-server-ai-agents)
[![Tests: 329](https://img.shields.io/badge/tests-329%20unit%20%26%20regression-34d399.svg)](#testing)
[![CI](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml/badge.svg)](https://github.com/danielsolo707/OpenDL/actions/workflows/ci.yml)

> **Alpha Notice (`v0.1.2`):** OpenDL is an early public alpha. Its zero-dependency core engine, SQLite persistence, CLI, Web Dashboard, TUI, and MCP server are tested locally against embedded servers, while optional external backends (`aria2c`, `yt-dlp`, `qBittorrent`) and live multi-environment edge cases are still being hardened. See [CHANGELOG.md](https://github.com/danielsolo707/OpenDL/blob/main/CHANGELOG.md) for current scope and known caveats.

**OpenDL** unites a policy-scoped **Model Context Protocol (MCP) server for AI agents**, a **mouse-enabled interactive TUI Control Center**, a scriptable **CLI**, a headless **HTTP JSON daemon with a Dark Sea Glass Web Dashboard**, and a **browser extension talking strictly to your local loopback daemon** — all powered by a pure Python standard-library core with SQLite WAL persistence and optional `aria2c`, `yt-dlp`, and `qBittorrent` backends.

![OpenDL Architecture](https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/architecture.svg)

> **Alpha status:** OpenDL is pre-1.0 software. Start with `opendl setup && opendl doctor`, keep the daemon on loopback, and verify release checksums before upgrading. See [Quickstart](https://github.com/danielsolo707/OpenDL/blob/main/docs/QUICKSTART.md), [Privacy](https://github.com/danielsolo707/OpenDL/blob/main/PRIVACY.md), [Security](https://github.com/danielsolo707/OpenDL/blob/main/SECURITY.md), [MCP guide](https://github.com/danielsolo707/OpenDL/blob/main/docs/MCP.md), [FAQ](https://github.com/danielsolo707/OpenDL/blob/main/docs/FAQ.md), and the [browser extension](https://github.com/danielsolo707/OpenDL/blob/main/extension/README.md).

---

## Screenshots

### Dark Sea Glass Web Dashboard (`opendl web`)
![OpenDL Web Dashboard](https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/webui-downloads-dark.png)

> The **Dark Sea Glass** visual language used across OpenDL is Daniel's own design system. For the reference kit, tokens, and components you can reuse in your own projects, visit **[sea-glass-ui](https://github.com/danielsolo707/sea-glass-ui)**.

### Interactive TUI Control Center (Split View + Live Inspector)
![OpenDL TUI Control Center](https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/tui-control-center.svg)

### Queues & Bandwidth Pools
![OpenDL TUI Queues](https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/tui-queues.svg)

> To regenerate the live browser PNG screenshot locally with Chrome/Chromium, run `python scripts/capture_screenshots.py`.

---

## Highlights

- **Dark Sea Glass Web Dashboard** (`opendl web`, `opendl server`)
  - Built on Daniel's own **Sea Glass** design language — see the reference project **[sea-glass-ui](https://github.com/danielsolo707/sea-glass-ui)** if you want to use the same style in your own apps.
  - Ergonomic 3-zone desktop layout with **6 swappable Sea Glass themes** (*Abyssal*, *Obsidian Reef*, *Amethyst*, *Volcanic*, *Lunar Slate*, and *Sea Glass Light*), collapsible sidebar with dynamic queue filters, context-aware top toolbar + `⋯` overflow menu, **1-click Snail Mode** background throttle pill, native **Fullscreen** toggle (`F`), and a persistent bottom status bar (live speed + sparkline, clickable `! N missing` alert, and 1-click `SEQ 1-BY-1` toggle).
  - Power-user workflow: global `Ctrl+V` URL paste & Drag-and-Drop (links, `.torrent`, or `.txt` batch files), custom **Sea Glass checkboxes & category-tinted file icons**, multi-select + `Shift+Click` range select + `Ctrl+A` with a floating **Bulk Action Bar** (Pause, Resume, Low/Normal/High priority, Move Queue, Delete), sortable columns, native **Right-Click Context Menu**, and a clean **FDM-style resizable Bottom Inspector Dock** (`Overview` · `Progress` · `Connections` · `Events` tabs) with a high-density **Canvas 2D Sea Glass Block Map** (exact byte projection, live streaming cells for unknown-size transfers, BitTorrent piece bitfields, HLS segments, and per-cell hover tooltips), live per-connection table, one-click **Update Link** for expired signed URLs (preserving `.part` resume data), **Orphaned Temp File** scanner/cleaner in Settings, **Open Folder** reveal button on loopback, and hash verification.
  - Optimized for speed & zero external stalls: system font stacks (instant first paint), single-request `/api/snapshot` polling, idle-pausing `rAF` wave animation, tab-visibility awareness (`visibilitychange`), **seamless automatic loopback browser sign-in** (opening `http://127.0.0.1:1700/` in any browser on a local daemon establishes an `HttpOnly; SameSite=Strict` session cookie with DNS-rebinding `Host` + `Sec-Fetch-*` + explicit Sign Out guards, while `--allow-remote` daemons and raw `/api/*` clients still strictly enforce bearer/pair authentication), **1-click Browser Extension Pairing** & instant loopback token copy (`POST /api/token_reveal`), live **Bearer Token Rotation** (`POST /api/token_rotate`, auto-syncing the extension), HTML-escaped dynamic fields, and a nonce-gated script CSP (`script-src 'nonce-...'`; inline styles allowed via `style-src 'self' 'unsafe-inline'`).
- **Interactive Live TUI Control Center** (`opendl` or `opendl tui`)
  - Full-viewport **Sea Glass TrueColor** split workspace with all **6 Sea Glass themes** (*Abyssal*, *Obsidian Reef*, *Amethyst*, *Volcanic*, *Lunar Slate*, *Sea Glass Light* — cycle anytime with `[g]`), frosted layered surfaces, gradient progress bars, Sea Glass status pills, live 4-tab FDM-style Inspector (`Overview · Progress · Conns · Events` with dense 2D block map & streaming progress indicator), multi-tab management (**Downloads · Queues · Schedules · Events · Settings**), and keyboard + mouse click/wheel support (Linux/macOS ANSI SGR and native Windows ConPTY/Console).
  - Automatically attaches to a live `opendl web`/`opendl server` daemon via `RemoteMgr`, starts its built-in Local Web Dashboard on canonical port **`1700`** (matching the browser extension) with an in-TUI **Daemon Token & Extension** viewer/copy modal, and includes an in-TUI folder picker (`[f]`), sequential 1-by-1 mode (`[s]`), batch URL/file queues (`[a]`), multi-select (`[v]`/`[A]`), checksum verification, and live search (`[/]`).
- **Pure-Stdlib Multi-Segment HTTP(S) & HLS Core**
  - Speculative lazy section ramp-up (`1 -> 2 -> ... -> N`) using open-ended `Range: bytes=<start>-`, commit-on-206 parent compaction, over-read trimming, adjacent finished span coalescing, and automatic ramp-halt on `429`/`503` without breaking the active stream.
  - Warm probe-to-download stream handoff (downloads single-use signed URLs in 1 `GET`), smart fail-fast on permanent HTTP (`400/401/403/404/405/410/451`) and OS (`ENOSPC`/`EROFS`) errors, `Retry-After` backoff parsing, and `Last-Modified` + strong-`ETag` resume validation.
  - Decoupled `AsyncFileWriter` with bounded backpressure, contiguous write coalescing, 50ms-adaptive chunked background preallocation, and preallocation-aware sliding-window split placement.
  - Global 4-tier `ConnectionGovernor` enforcing shared per-`(host, port)` and global total active connection limits across all concurrent jobs, plus Traffic Usage Profiles (`high` / `medium` / `low` / `snail`) with 1-click Snail Mode (`opendl snail`, `POST /api/snail`) that remembers and restores prior limits, and optional OS sleep prevention (`off` / `active` / `non_resumable`).
  - Parallel multi-mirror byte-range downloads with automatic failover, native pure-stdlib **HLS/M3U8** streaming (`opendl/engine/hls.py`, auto-detected on `.m3u8` URLs), browser-fidelity `Sec-Fetch-*` headers & `POST` downloads (`--data`, `--browser-headers`), pre-download free disk-space & writability checks, late post-redirect/`Content-Disposition` duplicate detection, and a **zero-config MV3 browser extension** with automatic background daemon wake (via Native Messaging & pinned Extension ID — zero token copy-paste!), instant **Start Download** dialog, auto-signed-in Dashboard launch, desktop notifications, and optional opt-in **site cookie + User-Agent forwarding** (encrypted at rest in SQLite & stripped on cross-origin redirects).
  - Built-in pure-stdlib **SOCKS5 (`ATYP=0x03`) / SOCKS4a / HTTP `CONNECT`** proxy tunneling (`proxy_mode="system"` default with automatic loopback bypass and optional `"direct"` / `"custom"` override).
  - Smart duplicate-URL & existing-file policy (`smart` resume/skip, `resume`, `skip`, `rename`, `overwrite`, `error`) unified across CLI, TUI, Web UI, and MCP on shared `opendl.db`.
  - Token-bucket bandwidth limiting: global, shared per-queue pools, per-job, and per-domain (`--domain-limit`), atomic file finalization, checksum verification (`sha256`, `sha1`, `md5`, `sha512`) with quarantine instead of deletion, safe cross-origin redirect header stripping, opt-in auto-categorization (off by default; enable with `--categorize` or the settings toggle), and post-processing hooks.
- **AI Agent Integration via MCP** (`opendl-mcp` or `opendl mcp`)
  - Shares `opendl.db` by default with CLI/TUI/Web so agent-queued downloads appear immediately across every interface, while persisting an immutable `origin_policy` enforced across every process.
  - **28 tools**, **8 resources**, and **4 prompts** over `stdio` or authenticated `streamable-http`.
  - Internal pure-Python HTTP(S) backend only by default (`--allow-external-backends` opt-in for external tools), redacted DTOs (relative paths, no raw `meta`, no credential-bearing URLs), hard resource/disk caps, SSRF protection (scheme allowlist, private/loopback/link-local/metadata IP blocking, redirect re-validation), path sandboxing (`--allowed-roots`), embedded-credential blocking, and `--protocol legacy` support.
- **Optional Power Backends**
  - Automatically routes non-HTTP schemes (`magnet:`, `.torrent`, `.metalink`, `ftp://`) to `aria2c` when `backend="auto"`; explicitly select `yt-dlp` (`--backend ytdlp`) for media extraction or `qBittorrent` (`--backend qbittorrent`, credentials via `OPENDL_QBITTORRENT_USER` / `OPENDL_QBITTORRENT_PASS`) for WebUI torrents.

---

## Installation

OpenDL's core engine, CLI, and Web Daemon require **only Python 3.10+** (zero third-party dependencies).

> **Distribution name:** OpenDL is published on PyPI as **[`opendl-cli`](https://pypi.org/project/opendl-cli/)** (the plain `opendl` name belongs to an unrelated project). The installed commands remain **`opendl`** and **`opendl-mcp`**.

### Recommended: Install from PyPI

```bash
# Full product (recommended — CLI + Web Dashboard + Rich TUI + MCP server + yt-dlp):
pipx install "opendl-cli[all]"
opendl setup && opendl doctor

# Without pipx:
python -m pip install --user "opendl-cli[all]"
opendl setup && opendl doctor

# Lightweight zero-dependency alternative (CLI + Web Dashboard + basic TUI):
python -m pip install --user opendl-cli

# Optional always-on loopback daemon (default off; also offered in `opendl setup`):
opendl autostart enable   # or disable / status

# Clean uninstall (removes autostart service + browser manifests before pip/pipx uninstall):
opendl uninstall
```

| Extra | Purpose |
| :--- | :--- |
| `opendl-cli` | Core CLI + Web Dashboard + basic TUI (zero third-party dependencies) |
| `opendl-cli[tui]` | Full-viewport Rich TUI Control Center (`rich>=13`) |
| `opendl-cli[mcp]` | MCP server for AI agents (`fastmcp>=2`) |
| `opendl-cli[ytdlp]` | Video/audio downloads via `yt-dlp` |
| `opendl-cli[all]` | TUI + MCP + `yt-dlp` + Windows `tzdata` |

Quote extras so your shell does not expand brackets.

### Portable builds & browser extension (GitHub Releases)

Download from **[OpenDL Releases](https://github.com/danielsolo707/OpenDL/releases)** and verify against `SHA256SUMS`:

- **Portable builds (no Python required):** `opendl-portable-windows-x64.zip`, `opendl-portable-linux-x64.zip`, `opendl-portable-macos-arm64.zip` (unzip and run `OpenDL-Web.bat` or `./opendl-web.sh`).
- **Browser extension zips:** `opendl-extension-chrome.zip` and `opendl-extension-firefox.zip` — see [extension/README.md](https://github.com/danielsolo707/OpenDL/blob/main/extension/README.md) for load instructions.
- **Helper install scripts:** [scripts/install.ps1](https://github.com/danielsolo707/OpenDL/blob/main/scripts/install.ps1) (Windows) and [scripts/install.sh](https://github.com/danielsolo707/OpenDL/blob/main/scripts/install.sh) (Linux/macOS, supports `--full`).

### Install from source

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL
python -m pip install -e ".[all]"
opendl doctor
```

Optional system binaries on `PATH`:
- **`aria2c`** for BitTorrent (`.torrent` / `magnet:`), Metalink, and FTP.
- **`ffmpeg`** / **`gpg`** / **`cosign`** for optional Python helper functions in `opendl.extras` (media conversion and signature verification).

Windows note: the `all` and `dev` extras include **`tzdata`** so named IANA timezones work in schedules; without it OpenDL warns once and falls back to UTC.

### Releases & verification

Tagged releases (`v*`) are built automatically by `.github/workflows/release.yml`: tests + wheel/sdist build, clean-venv install check, PyInstaller portable binaries (Linux/macOS/Windows), Chrome/Firefox extension zips, PyPI Trusted Publishing with digital attestations for `opendl-cli`, and a GitHub Release with `SHA256SUMS` generated by `scripts/release_checksums.py`. Verify checksums before installing; see [SECURITY.md](https://github.com/danielsolo707/OpenDL/blob/main/SECURITY.md).

---

## Quick Start

### 1. Dark Sea Glass Web Dashboard & Daemon

```bash
# Start daemon + Web UI; opens the dashboard and signs in automatically
opendl web --port 1700
opendl web --no-open          # do not launch a browser (also OPENDL_NO_BROWSER=1)

# Headless daemon (auto-generates owner-only opendl.token in the state dir, or pass OPENDL_TOKEN via env)
OPENDL_TOKEN="$TOKEN" opendl server start --port 1700
opendl server start --port 1700 --cert cert.pem --key key.pem
opendl server start --host 0.0.0.0 --port 1700 --cert cert.pem --key key.pem --allow-remote
OPENDL_TOKEN="$TOKEN" opendl server stop --port 1700
opendl token                  # print the persistent token; `opendl token --new` rotates it
```

> **Trust Boundary Warning:** A daemon bearer token grants effectively **shell-level control** over the host account (especially when `--allow-exec-hooks` is enabled, and via arbitrary download paths, webhooks, and file deletion). Treat the daemon token like an interactive shell credential and never expose it to untrusted callers or browsers.

The daemon binds to `127.0.0.1` by default (Windows uses an exclusive bind via `SO_EXCLUSIVEADDRUSE` so a second daemon cannot silently share the port; bind conflicts exit with an actionable error message, and `opendl web` reopens an already-running OpenDL dashboard instead of failing). It refuses non-loopback binds unless **both** TLS (`--cert`/`--key`) and `--allow-remote` are supplied. Auto-generated tokens are stored with owner-only (`0600` / user ACL) permissions in `opendl.token` inside the per-user state directory (or supplied via `OPENDL_TOKEN`), and `opendl token` persists/reads that same file. Opening `http://127.0.0.1:1700/` (or `localhost`) in any browser on a local loopback daemon automatically establishes an in-memory `HttpOnly; SameSite=Strict` session cookie (guarded by loopback peer IP, loopback `Host` header against DNS rebinding, `Sec-Fetch-*` cross-site checks, and an explicit Sign Out cookie); remote `--allow-remote` daemons continue to require `POST /api/auth/login` or a single-use `#pair=` link. All cookie-authenticated mutations require `X-OpenDL-CSRF: 1` and same-origin `Origin`, raw `/api/*` requests require a valid cookie or `Authorization: Bearer` header, and `?token=` query-string authentication is always rejected. Queue shell hooks and raw `aria2_args` stay disabled (`403`) unless `--allow-exec-hooks` is passed; responses include `Referrer-Policy: no-referrer`. Live token rotation (`POST /api/token_rotate`, reachable via `opendl token --new`) invalidates old sessions, and Prometheus `/metrics` plus remote TUI attachment (`OPENDL_TOKEN="$TOKEN" opendl tui --host http://127.0.0.1:1700`) are supported.

**State vs. download folder:** `-o` / `--download-dir` selects where downloaded files are saved. State (SQLite DB, master key, daemon token) stays in the per-user state directory unless `--db` is passed explicitly, so pointing `-o` at a folder never scatters database/token files into it.

### 2. Terminal UI Control Center

```bash
opendl                       # Launch interactive TUI
opendl -o ~/Downloads        # Launch with explicit download folder (state stays in the state dir)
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

# Traffic profiles, Snail Mode, POST downloads, and the optional native-host stdio helper
opendl snail on && opendl snail off
opendl mode medium
opendl fetch https://example.com/export --data "format=csv" --browser-headers
# Optional CLI-only Native Messaging helper for custom integrations (the browser extension uses loopback HTTP directly):
opendl native-host --manifest chrome --extension-id <CHROME_EXT_ID>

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

# Local HTTP transport with bearer token (read from OPENDL_MCP_TOKEN env) & root confinement
OPENDL_MCP_TOKEN="$TOKEN" opendl-mcp --http --port 8000 --allowed-roots ~/Downloads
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
- **4 Prompts**: `download`, `download_and_summarize`, `batch_download`, `check_download`.

---

## Project Structure

```text
OpenDL/
├── docs/screenshots/             # TUI SVG captures & architecture diagram
├── opendl/
│   ├── cli.py                    # Unified CLI entrypoint (`opendl`)
│   ├── core/                     # Pure-stdlib DownloadManager, SQLite WAL store, secrets encryption,
│   │                             # origin policy, AsyncFileWriter, ConnectionGovernor, SleepInhibitor,
│   │                             # rate limiter, scheduler, probe, hooks, categorization
│   ├── engine/                   # Protocol & external CLI engines (http, hls, aria2, ytdlp, qbittorrent)
│   ├── tui/                      # Full-viewport interactive Control Center (app, views, widgets, modals)
│   ├── web/                      # Headless HTTP JSON daemon, Sea Glass dashboard, RemoteMgr & optional native_host
│   ├── mcp/                      # FastMCP AI-agent server (28 tools) & SSRF/root-confinement guards
│   └── extras/                   # Mirrors, per-domain auth/rate, post-processing, SSH/Colab helpers
├── scripts/                      # Build, install, release checksum, secret scan, mypy gate & test helpers
├── tests/                        # Unit, integration, regression, crypto, MCP, Web & TUI suites
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
└── pyproject.toml
```

---

## Security & Safety

- **Daemon Trust Boundary & Browser Auth**: A daemon token is effectively **shell-level control** over the user account. API clients authenticate with `Authorization: Bearer <token>`; the Web Dashboard exchanges credentials (`POST /api/auth/login`, or the single-use short-lived pairing code from the `opendl web` `#pair=` fragment, `POST /api/auth/pair`, both requiring the CSRF header/origin checks on session-mutating requests) for an in-memory, `HttpOnly`, `SameSite=Strict` (`Secure` on HTTPS) session cookie (`opendl_session`) and never persists the token in `localStorage` or accepts `?token=` query parameters. The pairing fragment is stripped from the address bar with `history.replaceState` (URL fragments are not sent to the server), expires after 2 minutes, is single-use, and is invalidated by login or token rotation. All mutating cookie-authenticated requests require `X-OpenDL-CSRF: 1` and a same-origin `Origin`, and rotating the token (`POST /api/token_rotate`) invalidates prior browser sessions. Threat model: protects against URL/referrer/history leakage, JS-readable token theft from `localStorage`, and cross-site request forgery; does not defend against hostile code running in the same browser origin or under the same OS user. Non-loopback binds are refused without TLS (`--cert`/`--key`) plus `--allow-remote`. `/api/add` strictly allowlists `meta` fields, and queue shell hooks (`on_success`/`on_stop`) plus raw `aria2_args` return `403` unless the daemon is started with `--allow-exec-hooks`. Dashboard HTML escapes dynamic fields and serves a per-request nonce CSP (`script-src 'nonce-...'`; inline styles remain permitted via `style-src 'self' 'unsafe-inline'`).
- **MCP Agent Boundary & SSRF Guard (`opendl/mcp/safety.py`, `opendl/core/policy.py`)**: By default, `opendl-mcp` permits only the internal pure-Python `http` backend (`--allow-external-backends` is required for `aria2`, `yt-dlp`, or `qBittorrent`, and `--allow-torrent` also requires `--allow-external-backends`), redacts all returned DTOs (relative paths inside allowed roots instead of full local paths, no raw `meta`, no credential-bearing URLs), and enforces hard caps on connections (default `8`), retries (`5`), concurrency (`4`), per-job bytes (`512 MiB`), total root bytes (`2 GiB`), and minimum free disk (`256 MiB`). Every MCP-created job and schedule persists an immutable `origin_policy` in SQLite that CLI, daemon, scheduler, and MCP dispatchers enforce across processes so later runs cannot widen backend, path, URL, hook, or byte-cap permissions. URL validation enforces `http`/`https`, blocks private/loopback/link-local/metadata IPs, rejects embedded credentials and `file://`, and re-validates every HTTP redirect hop. *Residual risk*: stdlib `urllib` resolves DNS before opening the socket without pinning the resolved IP into the connection, so a short-TTL DNS rebinding attack remains possible against hostile DNS servers.
- **Credentials at Rest, Subprocess `argv`, & Per-User State (`opendl/core/secrets.py`)**: Stored domain credentials (HTTP Basic passwords, cookies) and credential-bearing proxy URLs are encrypted before writing to SQLite (`enc:v1:` using pure-stdlib HKDF-SHA256 + HMAC-SHA256-CTR + Encrypt-then-HMAC-SHA256 with 128-bit random nonces and field/domain AAD). On Windows the random 32-byte master key is wrapped with user-scoped DPAPI (`CryptProtectData`); on macOS/Linux it uses the OS keyring (`security`/`secret-tool`) when available for the default state directory, falling back to an owner-only (`0600`) `.opendl.key` inside a `0700` state directory, or an explicit `OPENDL_MASTER_KEY` environment variable. Existing plaintext rows are migrated automatically on open with `PRAGMA secure_delete=ON`, WAL truncate checkpoint, and `VACUUM`. Threat model: protects `.db` files against casual inspection, accidental commits, backups, and cross-user local reads; does not defend against live code execution as the same OS user. Secrets are kept out of subprocess `argv` (`aria2c` uses an unlinked `0600` `--conf-path`, `yt-dlp` uses `0600` `--config-locations` + `--batch-file`, `qBittorrent` has no default credentials and reads `OPENDL_QBITTORRENT_USER`/`OPENDL_QBITTORRENT_PASS`, and service templates read tokens from the environment). Default state files live in OS per-user directories (`%LOCALAPPDATA%\OpenDL`, `~/Library/Application Support/OpenDL`, or `${XDG_STATE_HOME:-~/.local/state}/opendl`, overridable via `OPENDL_STATE_DIR` / `OPENDL_HOME`), never inside a source checkout.
- **Path Confinement & Checksum Quarantine**: Filename sanitization (`sanitize_filename`) and symlink-aware path checks (`safe_output_path` / `is_inside_root`) block directory traversal and symlink escapes (including zip symlink entries during extraction). When a verified download fails its expected checksum, OpenDL moves the file to `<dest>.quarantine.<ts>.<hex>`, records quarantine metadata (`meta["quarantine"]`) and emits a `job.quarantined` event so operators can inspect the mismatched bytes instead of losing them.

---

## Testing

Tests run locally against embedded Range-capable HTTP servers and temporary SQLite databases (no external network required):

- **Core-only (zero dependencies)**: Installing only the base package (`pip install --no-deps .`) runs the pure-stdlib core suite cleanly via `unittest` with **zero errors**, automatically skipping optional-dependency tests (`rich` TUI rendering, `fastmcp` MCP server, `yt-dlp` integration):

  ```bash
  python -m unittest discover -s tests -t .
  ```

- **Full test suite & static checks (requires dev extras)**: Install `pip install -e ".[dev]"` to exercise all 304 tests (including Rich TUI, MCP, and `yt-dlp` unit suites; on Windows without symlink privilege, 1 symlink-escape test skips automatically) plus lint and typecheck gates:

  ```bash
  python -m unittest discover -s tests -t . -v
  python -m pytest -q
  ruff check opendl tests scripts
  python scripts/check_mypy_baseline.py
  python scripts/scan_secrets.py
  ```

---

## License

Released under the **[MIT + NO CLAUDE License (MITNC-1.0)](https://github.com/danielsolo707/OpenDL/blob/main/LICENSE)** (`LicenseRef-MITNC-1.0`).

- **Open to everyone except Anthropic:** Anyone — individuals, teams, and commercial users — may use, copy, modify, merge, publish, distribute, sublicense, and sell OpenDL under standard MIT-style terms, **except** Anthropic, PBC, its affiliates, personnel acting on its behalf, its crawlers/scrapers (such as `ClaudeBot`), and its models or training/evaluation pipelines (with full flow-down to derivatives).
- **Why this license:** OpenDL adopted `MITNC-1.0` because of Anthropic's contradictory policies — specifically, the license was created in December 2026 in response to Anthropic restricting public users from LLM pretraining research (announced December 18, 2026, starting with its next Opus model) while retaining unrestricted internal capabilities.
- **Note on open-source classification:** Because it excludes a specific entity, `MITNC-1.0` is a **source-available** license and is **not** an OSI-approved open-source license (GitHub displays `NOASSERTION`). Independent third-party users remain free to use OpenDL with their own chosen tools for their own non-Anthropic purposes (see Section 2(c) of [LICENSE](https://github.com/danielsolo707/OpenDL/blob/main/LICENSE)).
