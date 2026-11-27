# OpenDL — unified terminal download manager (humans + AI agents)

**OpenDL** (`opendl` 0.1.0) is a real, working **download manager for terminal users AND AI agents**. Pure-Python 3.10+ core (stdlib-only, no required third-party deps); **attractive TUI**; full **CLI**; headless **daemon + web dashboard**; **MCP** server; queues; scheduling; hooks; optional `aria2c` / `yt-dlp` / `qBittorrent`. **82 tests.**

> **Precise sharing model:** MCP/web/server/CLI/TUI use the **same `DownloadManager` core** + **same `opendl.db`** (SQLite; persistent jobs/queues/schedules/events) **if `-o`/`--db` is the same**. But separate **processes** have separate in-memory runtime (`_active`, pause/stop flags, scheduler, workers, rate-limiters). **`opendl tui` is local by default; `opendl tui --host … --token …` connects the TUI to a running `opendl web`/`opendl server` daemon** (`opendl.remote.RemoteMgr`, `/api`, token) so TUI + web share **one live backend process**.

---

## Install

```bash
git clone <this-repo> && cd OpenDL
pip install -e .            # core; `opendl` + `opendl-mcp` on PATH
pip install -e ".[mcp]"     # + FastMCP for MCP
pip install -e ".[all]"     # + rich + yt-dlp + fastmcp
# optional external engines:
#   aria2c on PATH  (apt install aria2 / winget install aria2.aria2)
#   yt-dlp          (pip install yt-dlp)
```

CLI entries: `opendl`, `opendl-mcp`. No required third-party core deps.

---

## Quick start — **TUI**

```bash
opendl                      # bare `opendl` OPENS THE ATTRACTIVE TUI
opendl tui                  # explicit (local)
opendl web --port 1700      # backend + web
opendl tui --host http://127.0.0.1:1700 --token TOKEN   # TUI on the SAME live backend
opendl -o Downloads         # choose download dir
```

TUI keys: `q` quit, `p` pause-all, `r` resume-all, `x` cancel-all, `a` add, `+/-` concurrency, `/` search, `?` help. (`rich` if installed; plain fallback; no-TTY safe.)

## Web dashboard

```bash
opendl web --port 1700                 # → http://127.0.0.1:1700/   (GET / + /dashboard + /metrics)
# + `opendl tui --host http://127.0.0.1:1700 --token TOKEN`  → TUI on same live backend
opendl server start --port 1700        # headless daemon API (+ web at /)
opendl server start --port 1700 --token "$TOKEN"
```

Browser: `http://127.0.0.1:1700/?token=$TOKEN`. Local-only by default; **token + TLS + not publicly exposed**.

## CLI

```bash
opendl add URL...                 # queue            opendl add --batch urls.txt --confirm
opendl fetch URL -o Dir           # one-shot         opendl --connections 8 --max-download-limit 5000000 fetch URL
opendl ls [--json|--output-version 1]                  opendl status        opendl log -n 20
opendl pause ID   opendl resume ID   opendl cancel ID   opendl refresh ID [URL]   opendl rm ID [--purge]   opendl limit ID N
opendl wait [ID...]               opendl queue ...    opendl schedule add|ls|rm   opendl schedule add --kind daily --at 02:00 --url URL
opendl metrics                    opendl service [--install]   opendl connect HOST [--local-port N --ssh-user U] [--token T]
opendl config                     opendl token       opendl mcp [...]   opendl version   opendl --help
```

- **backends**: `--backend auto|http|native|aria2|ytdlp`; `opendl --backend aria2 fetch X.torrent`; `opendl --backend ytdlp fetch VIDEO_URL`. 
- **speed/quality**: `--connections`, `--max-download-limit` (bytes/s), `--max-concurrent`, `--retries`, `--checksum`, `--checksum-type sha256|sha1|md5|sha512`, `--no-categorize`. 
- **output**: `--output/-o`, `--json`, `--output-version 1`, `--versioned schema`. 

## Features

- **Multi-segment + resume** (`.opendl` + SQLite); **retries + backoff**; **speed-limit** (token-bucket; global + per-job + per-queue + **per-domain**); **checksum** + **`.sha256/.md5/SHSUMS/SHA256SUMS`** + **GPG/cosign**; **atomic finalize**; **size**; **mirrors/failover + fastest-mirror**; **redirect** (safe); **no-range fallback**. 
- **Protocols**: HTTP/HTTPS core; **FTP/SFTP/BitTorrent/Metalink** via `aria2c`; **magnet/.torrent + web-seed + DHT + tracker + seeding ratio/time**; **video/audio** via `yt-dlp`; **qBittorrent**; local. 
- **Queue**: named queues; priority; concurrency; pause/resume/cancel; `refresh`; `rm --purge`; `wait`. 
- **Scheduling**: `at`/`daily`/`weekly`/`interval` + start/stop window + `tz`. 
- **Hooks**: `on_success`/`on_stop` + **webhook/notify** + events. 
- **Auto-categorize** + per-category rules. **watch-folder**. **RSS/Atom**. **profiles**. **post-processing** (extract/move/rename/**ffmpeg**/yt-dlp-post/hook). 
- **`opendl metrics` + `/metrics`. `opendl log`.** 
- **MCP** (21 tools + resources + prompts; stdio + streamable-http; **token**; safety). 
- **`service` + `connect`** (user-service snippets + SSH tunnel; not auto-installed; local-only + token + TLS). 
- **`opendl.colab` + `scripts/`**. 

## MCP (AI agents)

```bash
pip install -e ".[mcp]"
opendl-mcp                                 # stdio
opendl mcp --root Downloads                # subcommand
opendl-mcp --http --port 8000 --token "$OPENDL_MCP_TOKEN" --allowed-roots Downloads   # streamable-http (local-only + token)
```

```json
{ "mcpServers": { "opendl": { "command": "opendl-mcp", "args": ["--root", "Downloads"] } } }
```

**21 tools**: `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_refresh`, `opendl_rm`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version`. 
**Resources**: `opendl://version|config|jobs|jobs/{id}|queues|schedules|events`, `opendl://jobs/{id}/file`. **Prompts**: `download`, `download-and-summarize`, `batch-download`, `check-download`. 

**Agent safety**: scheme allowlist; **SSRF** (initial + **redirect re-validation**; block private/loopback/link-local/metadata; DNS-resolve); `file://` blocked; embedded-creds blocked; path sandbox; no arbitrary local read; no secrets; `purge` explicit; **`TokenVerifier`**; caps. 

## Security

- token **0600**; **no secrets in repo**; `.gitignore`; `redact`. 
- `sanitize_filename` + **traversal protection**. 
- hooks non-interactive; no auto `sudo`. local-only default; token; TLS; no public exposure; SSH tunnel. 

## Layout

```
opendl/  model ratelimit probe categorize store hooks scheduler core cli daemon tui webui colab
         mcp_server mcp_safety extras extra2
         engine/http engine/aria2 engine/ytdlp engine/qbittorrent
tests/   test_core test_mcp test_extras test_extra2 rangeserver   (82 tests)
scripts/ colab_test.py run_colab_tests.sh
PROJECT_PLAN.md MCP_PLAN.md FEATURES_PLAN.md HANDOFF.md CONTRIBUTING.md
pyproject.toml LICENSE .gitignore
```

## Test

```bash
python -m unittest discover -v          # local
python scripts/colab_test.py            # inside Colab
bash scripts/run_colab_tests.sh         # orchestrate fresh Colab VM (`colab` CLI)
```

Tests use a **local Range-capable HTTP server** + random files + **sha256**; no internet required. **Honest**: not "absolutely perfect"; see `FEATURES_PLAN.md` for ✅/🟡/⬜/❌. 

## Contributing / GitHub

See `CONTRIBUTING.md`. Local repo; **you** `git remote add origin …` + `git push`. **No secrets** are tracked. CI `.github/workflows/ci.yml`. 

## License

MIT.

