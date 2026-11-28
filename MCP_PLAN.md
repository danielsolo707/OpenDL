# OpenDL + MCP — Plan (humans AND agents)

> **Goal:** turn OpenDL into a **download manager for humans and AI agents**. Humans keep CLI + TUI + daemon; **agents connect over MCP (Model Context Protocol)** and can add/download/manage downloads. 
> Status: **implemented** (`opendl.mcp_server`, `opendl.mcp_safety`, `opendl-mcp`, 21 tools + 8 resources + 4 prompts, stdio + http + token, safety). Core `opendl` + **121 tests** green. `service`+`connect` implemented. (P9 Rust / P10 from-scratch BT remain out-of-scope; see `FEATURES_PLAN.md`.)

---

## 0) What I proposed earlier (recap) — and you chose MCP next

Honest residual gaps from my previous scoring (**not** implemented; candidates to add):
1. **`service` install** (start on login; systemd/Windows service) — not implemented. 
2. **`connect` remote** — not implemented; remote daemon = token + HTTP, user tunnels manually (e.g. SSH). 
3. **TUI enhancements** — minimal today; add mouse, `/` search, scrolling, help, `a`-add, queue editing; real-TTY keys aren't in automated tests. 
4. **Not from-scratch BitTorrent** — optional `aria2c`; FTP/SFTP/BitTorrent/Metalink need `aria2c`. 
5. **No absolute “zero bugs”** — iterate + test on your platform. 
6. **Scheduling `tz`** uses `zoneinfo` when available. 
7. **Migrate core to Rust** — my earlier suggestion; optional future; not required.
8. **Fetch real TUI keyboard interaction into tests.**

→ **This plan adds MCP on top**, without rewriting the core.

---

## 1) Good, useful features to add (besides MCP)

**Download engine**
- **Mirror/failover + fastest-mirror** selection; multi-source. 
- **Per-domain concurrency + rate limits**; global + per-job + per-queue + **night/scheduled bandwidth + total quota**. 
- **Auth per domain**: cookies, headers, `Authorization`, `netrc`, proxy, client TLS. 
- **Checksum from `.sha256/.md5/SHSUMS` files** + **GPG/`cosign` signature verify** + `--check-integrity`. 
- **Resume robustness**: `.opendl`, HTTP `ETag/If-Range`, `416`, server-no-range fallback. 
- **BitTorrent extras**: magnet + `.torrent`, **web-seed**, DHT, tracker, **seeding rules**, ratio, `--seed-time`. 
- **Watch folder / inbox**: drop URLs/`.torrent`, auto-add. 
- **RSS/Atom**: scheduled feed → download new items. 
- **Download profiles/templates** + **per-category rules**. 
- **Post-processing**: extract archives, rename/move, `ffmpeg`, `yt-dlp` post-processors, hook scripts. 
- **Notifications**: webhook + desktop + email on complete/fail. 
- **`wait --json`, JSON everywhere**, stable schema; **metrics** (`/metrics`, `opendl log`). 
- **Events/webhooks + queue event scripts** (already have hooks; expand).

**Interfaces**
- **MCP server** (this plan). 
- Keep **CLI + TUI + daemon**; shared **`DownloadManager`** core; **`--json`**; **no-TTY safe**. 
- **`service` + `connect`** (fill earlier gaps). 
- **Colab helper + `opendl run` on Colab** (already have `opendl.colab` + `scripts/`).

---

## 2) MCP integration — what MCP gives

**Model Context Protocol (MCP)**: standard way for AI agents/apps to discover + call **tools**, read **resources**, use **prompts**, from a server. 

**OpenDL MCP server exposes:**
- **Tools** (21 actions): `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_refresh`, `opendl_rm`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version` (supporting `backend="ytdlp"` and `"aria2"`). 
- **Resources** (read-only data): `opendl://config`, `opendl://jobs`, `opendl://jobs/{id}`, `opendl://queues`, `opendl://schedules`, `opendl://events`, `opendl://version`, `opendl://jobs/{id}/file` (**confined**; only completed files inside allowed roots; no arbitrary local read). 
- **Prompts**: `download`, `download-and-summarize`, `batch-download`, `check-download`. 

**Transports:**
- **stdio** (default; local agent spawns `opendl-mcp`; `command` + `args`; no network). 
- **streamable-http** (remote agents; `http://127.0.0.1:PORT/mcp`; **bearer token**; local-only default; TLS + no public exposure unless explicit). 

**Humans + agents share the same `DownloadManager`, queue, scheduling, persistence (`opendl.db`), events, hooks, and safe output.** An agent's `opendl_add` appears in the human's `opendl ls` / TUI; a human pauses in TUI → agent sees `opendl_status`. 

---

## 3) Architecture

```
OpenDL/
  opendl/                 # existing core (DownloadManager, engine, daemon, cli, tui)  [UNCHANGED]
  opendl/mcp_server.py    # NEW: FastMCP server wrapping DownloadManager
  opendl/mcp_tools.py     # NEW: tool impls (thin wrappers) + JSON schema + safety
  opendl/mcp_resources.py # NEW: resources
  opendl/mcp_safety.py    # NEW: SSRF/path/auth/scheme validation, sandboxed roots
  tests/test_mcp.py       # NEW: 33+ tests for MCP tools + safety + transport
[project.scripts]
  opendl = "opendl.cli:main"
  opendl-mcp = "opendl.mcp_server:main"     # or `opendl mcp` subcommand
[project.optional-dependencies]
  mcp = ["fastmcp>=2"]   # or `mcp>=1` official SDK
```

**`mcp_server.py` sketch (FastMCP — verified current API):**
```python
from fastmcp import FastMCP
from opendl.core import DownloadManager

mcp = FastMCP("opendl")
mgr = DownloadManager(download_dir="...", db_path="...")
mgr.start()

@mcp.tool
def opendl_add(url: str, output: str | None = None, queue: str = "default",
               connections: int = 4, speed_limit: int = 0, checksum: str | None = None,
               checksum_type: str = "sha256", backend: str = "auto", priority: int = 0) -> dict:
    """Add a download; returns job id + safe receipt."""
    ...

@mcp.tool
async def opendl_fetch(url: str, output: str | None = None, checksum: str | None = None,
                       backend: str = "auto") -> dict:
    """One-shot download; returns dest + sha256 + size + verified."""

@mcp.tool
def opendl_ls(status: str | None = None, queue: str | None = None) -> list[dict]: ...

@mcp.tool
def opendl_status(id: str) -> dict: ...

@mcp.tool
def opendl_pause(id: str) -> dict: ...
# ... resume/cancel/refresh/rm/limit/wait/queue/schedule/events/config/checksum ...

@mcp.resource("opendl://jobs")
def jobs_resource() -> str: ...

@mcp.prompt
def download(url: str) -> str: ...

def main():
    # stdio default; `opendl-mcp --http [--port N] [--token ...]`
    mcp.run(transport="http", host="127.0.0.1", port=8000)  # or mcp.run() for stdio
```

---

## 4) Safety for agents (important; agents are untrusted input)

- **Scheme allowlist**: `http/https` (+`ftp/sftp` if explicitly enabled); block `file://` reads of arbitrary local paths; block `magnet` unless torrent enabled. 
- **SSRF protection**: resolve host; **block private/loopback/link-local** (`127.0.0.1`, `::1`, `10/8`, `192.168/16`, `172.16/12`, `169.254.169.254`, `fc00::/7`, `fe80::/10`) unless explicitly allowed; re-check on redirect; block `localhost`. 
- **Path sandbox**: downloads confined to `allowed_roots`; `sanitize_filename` + traversal protection (already in `probe.py`); no writing outside; output names safe. 
- **No secrets**: never expose token/passwords; `.gitignore`; `opendl.token` 0600; don't log secrets. 
- **Auth**: MCP **bearer token** for http transport; stdio trusted local; scoped tool allowlist per token. 
- **Rate limits + size caps + concurrency caps + timeouts + retry caps** to prevent abuse; queue backpressure. 
- **No auto-execute hooks from agent unless allowed**; hooks non-interactive; `sudo` not granted. 
- **Confirmation** for destructive ops (`rm --purge`, `cancel`, `service stop`) via explicit `purge=true`. 
- **Provenance**: events/logging; `queue event commands` sandboxed. 
- **Honest receipts**: `status`, `verified`, `sha256`, `error`; never claim complete unless size+checksum verified.

---

## 5) Reuse other projects as a base (don't reinvent)

- **MCP framework**: **`fastmcp`** (`/prefecthq/fastmcp`, Python; verified `@mcp.tool`, `@mcp.resource`, `@mcp.prompt`, `mcp.run()`, `transport="http"`, `Context`, `ctx.report_progress`, automatic schema, protocol handling) **or** official **`mcp` Python SDK** (`mcp.server`, `stdio_server`, `StreamableHTTPSessionManager`, `FastMCP` in-SDK). `mcp-use` for fullstack. `@modelcontextprotocol/sdk` if Node. 
- **Download engines**: **`aria2c`** (JSON-RPC; already used), **`yt-dlp`**, **`rtorrent`**, **`qBittorrent` Web API**. 
- **Reference patterns**: **Surge** (CLI/headless/service/token/schema), **Ario** (queues/scheduling/hooks/daemon/categories), **aria2** (RPC + session), my **OpenDL** core. 
- **Schemas**: JSON Schema + `pydantic`. 
- **Existing MCP download servers**: if a suitable `aria2`/download MCP server exists, use as reference; but my core already exists. 
- **MCP tooling**: `mcp` inspector / `fastmcp dev`, MCP clients for testing.

---

## 6) What to do (concrete steps)

1. **Install**: `pip install -e .` + `pip install fastmcp` (extra `mcp`). 
2. **Create `opendl/mcp_server.py`** + `mcp_tools.py` + `mcp_safety.py`; register `opendl-mcp` script + `opendl mcp` subcommand. **Reuse `DownloadManager`.** 
3. **Implement tools** (thin wrappers returning JSON; same safe output as CLI `--json --output-version 1`). 
4. **Resources + prompts**. 
5. **Safety**: SSRF + path sandbox + scheme allowlist + token + caps. 
6. **Two transports**: `mcp.run()` stdio + `mcp.run(transport="http", host="127.0.0.1", port=...)`. 
7. **Tests `tests/test_mcp.py`**: list tools; call `opendl_fetch` on local Range server + sha256; `opendl_add/ls/pause/resume/cancel/rm/limit/wait`; scheduling; resources; prompts; **SSRF block**; **path traversal block**; **no secret leak**; **auth 401**; schema. 
8. **Test**: local + **Colab** (`python -m unittest discover`); `mcp` inspector; a real agent call. 
9. **Register with an agent**: 
   ```json
   { "mcpServers": { "opendl": { "command": "opendl-mcp", "args": ["--root", "Downloads"], "env": { "OPENDL_MCP_TOKEN": "..." } } } }
   ```
   or http: `{ "type": "http", "url": "http://127.0.0.1:8000/mcp", "headers": { "Authorization": "Bearer ..." } }`. 
10. **Keep docs**: README + `MCP_PLAN.md` + `HANDOFF.md`; **`opendl mcp --help`.** 
11. **Score** again (>9 target) + **nothing half-done**.

---

## 7) Phases

P0 recap+plan → P1 `mcp_server` skeleton + 1 tool → P2 full tools → P3 resources+prompts → P4 safety (SSRF/path/auth/caps) → P5 stdio+http → P6 tests (unit+Colab+MCP-client) → P7 docs+schema → P8 score.

---

## 8) Honest limits

- MCP doesn't replace aria2c/yt-dlp; it wraps my `DownloadManager` + optional adapters. 
- Agents are untrusted; safety (§4) is mandatory. 
- Remote http transport needs token + local-only + TLS + not exposed publicly. 
- "for agents" doesn't mean agents can read arbitrary local files; only confined download artifacts.

**Implemented.** `opendl/mcp_server.py`, `mcp_safety.py`, `opendl-mcp`, `opendl mcp`, `[mcp]`, `MCP_PLAN.md`, `tests/test_mcp.py`, **110 tests** (post-audit). (Project at `C:\Users\ASUS\Desktop\DanielEmpire\OpenDL`.)



