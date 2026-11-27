# OpenDL — unified terminal download manager

**OpenDL** (`opendl`) is a unified download manager that runs in the terminal. It merges the best features of **aria2**, **Surge**, **Ario**, **milmil7/dl**, **ytdlp-tui**, **ls-torrent-tui**, **rtorrent**, and **yt-dlp** into one project, and is itself **pure-Python** (stdlib-only core, Python 3.10+), so it runs anywhere — including **Google Colab** — with no required third-party packages.

> Status: working core + CLI + daemon + TUI + queue/scheduling + persistence + optional backends, with a full test suite. See `PROJECT_PLAN.md`, `HANDOFF.md`, and the final score in `HANDOFF.md`. Nothing here claims absolute perfection; run the tests.

---

## Features

- **Protocols**: HTTP/HTTPS (pure-Python core); **FTP/SFTP/BitTorrent/Metalink** via optional `aria2c`; **video/audio** via optional `yt-dlp`; **qBittorrent** Web-API adapter; `magnet`/`.torrent` + web-seed; local files.
- **Multi-segment downloads** (configurable connections), **resume** (`.opendl` + SQLite), **retries**, **speed limiting** (token bucket), **checksum** verification (sha256/sha1/md5/sha512), **atomic** finalize, **size** checks.
- **Queue**: named queues, priorities, **concurrency**, **pause/resume/cancel**, `refresh`, `rm [--purge]`, **restart-resume** (SQLite).
- **Scheduling**: one-time / daily / weekly / interval + start/stop windows + timezone (Ario-style).
- **Event hooks**: `on_success` / `on_stop`, non-interactive, env vars (`OPENDL_*`).
- **Auto categorization**: Video/Music/Document/Archive/Program/Image/Other + per-category folders (Ario-style).
- **Interfaces**: `opendl` **CLI**, **headless daemon** (HTTP JSON + **bearer token**), **TUI** (`rich` if installed; plain fallback; no-TTY safe), **`fetch`** without daemon, **batch** `--batch`, **`--confirm`**, **versioned JSON schema** (`--output-version 1`).
- **CLI verbs**: `add|get`, `ls`, `pause`, `resume`, `refresh`, `limit`, `rm`, `cancel`, `wait`, `fetch`, `server`, `queue`, `schedule`, `config`, `token`, `status`, `tui`, `version`.
- **Security**: token file (0600), no secrets in repo, filename sanitization + path-traversal protection, non-interactive hooks, local-only daemon by default.

---

## Install

```bash
# from source
pip install -e .
# or run without installing
python -m opendl --help

# optional
pip install rich          # prettier TUI
pip install yt-dlp        # video/audio backend
# aria2c binary on PATH    # BitTorrent/FTP/SFTP/Metalink backend (apt install aria2 / winget install aria2.aria2)
```

CLI entry point: `opendl`. 

---

## Quick start

```bash
# add + run a queue
opendl -o ~/Downloads add https://example.com/file.zip
opendl --max-concurrent 4 tui

# one-shot, no daemon
opendl fetch https://example.com/file.zip -o ~/Downloads --checksum <sha256>

# multi-connection + speed limit + checksum
opendl --connections 8 --max-download-limit 5000000 fetch https://example.com/big.iso

# batch
opendl add --batch urls.txt --confirm

# backend selection
opendl --backend aria2 fetch https://example.com/file.torrent
opendl --backend ytdlp fetch https://www.youtube.com/watch?v=...

# headless daemon + token
opendl server start --port 1700 --token "$OPENDL_TOKEN"
curl -H "Authorization: Bearer $OPENDL_TOKEN" http://127.0.0.1:1700/api/ls
curl -H "Authorization: Bearer $OPENDL_TOKEN" -d '{"url":"https://example.com/f"}' http://127.0.0.1:1700/api/add

# scheduling
opendl schedule add --kind daily --at 02:00 --url https://example.com/backup.tar.gz

# versioned JSON
opendl ls --json --output-version 1
```

---

## TUI keys (plain + rich)

Navigate list; `q` quit; `p` pause-all; `r` resume-all; `x` cancel-all; `a` add; `+`/`-` concurrency. (Keyboard needs a real TTY; CLI/daemon always work. Smoke rendering without a TTY is tested.)

---

## MCP (AI agents)

OpenDL ships a **Model Context Protocol** server for agents (download manager for **humans AND agents**). See `MCP_PLAN.md`.

```bash
pip install -e ".[mcp]"            # or: pip install fastmcp
opendl-mcp                          # stdio (local agent spawns it)
opendl mcp --root Downloads         # same, as subcommand
opendl-mcp --http --port 8000 --token "$OPENDL_MCP_TOKEN"   # streamable-http (local-only + token)
```

**21 tools**: `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_refresh`, `opendl_rm(purge)`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version`. **Resources**: `opendl://version|config|jobs|jobs/{id}|queues|schedules|events`, `opendl://jobs/{id}/file`. **Prompts**: `download`, `download-and-summarize`, `batch-download`, `check-download`.

**Agent safety**: scheme allowlist; **SSRF protection** (block private/loopback/link-local/metadata; DNS-resolve + re-check); `file://` blocked; embedded credentials blocked; **path sandbox** to allowed roots; no arbitrary local read; **no secrets** in output; **caps**; `purge` explicit; **bearer token** for http. Shares one `DownloadManager` with CLI/TUI/daemon + the same JSON-safe output.

```json
{ "mcpServers": { "opendl": { "command": "opendl-mcp", "args": ["--root", "Downloads"] } } }
```

---

## Layout

```
opendl/
  model.py ratelimit.py probe.py categorize.py store.py hooks.py scheduler.py
  core.py                 # DownloadManager
  engine/http.py          # pure-Python multi-segment + resume + limit + checksum
  engine/aria2.py         # aria2c JSON-RPC (optional)
  engine/ytdlp.py         # yt-dlp (optional)
  engine/qbittorrent.py   # qBittorrent Web API (optional)
  daemon.py cli.py tui.py colab.py
tests/                    # unittest suite (stdlib only)
scripts/colab_test.py     # run tests on Colab
scripts/run_colab_tests.sh
PROJECT_PLAN.md HANDOFF.md
```

---

## Test

```bash
python -m unittest discover -v          # local
python scripts/colab_test.py            # inside Colab
bash scripts/run_colab_tests.sh         # orchestrate fresh Colab VM via `colab` CLI
```

Tests use a **local Range-capable HTTP server** + random files + **sha256**; no internet needed (plus optional real backends when `aria2c`/`yt-dlp` are present).

---

## Honesty / limits

- Core verifies **size + checksum + resume**; it is not a re-implementation of full BitTorrent (uses `aria2c`/`rtorrent`/qBittorrent for that).
- **TUI interaction keys require a real TTY**; headless/CLI/daemon always work. Verified **smoke** rendering without a TTY.
- Optional backends are used **only if** `aria2c`/`yt-dlp` are installed; core works without them.
- Run the test suite on your platform; results are evidence, not a guarantee. See `HANDOFF.md` for verified vs not-verified and the **score**.
