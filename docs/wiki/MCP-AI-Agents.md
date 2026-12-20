# MCP Server for AI Agents

OpenDL includes a policy-scoped **Model Context Protocol (MCP)** server (`opendl-mcp` / `opendl mcp`) that lets AI coding and desktop agents queue, monitor, and verify downloads safely while sharing `opendl.db` with the Web Dashboard, TUI, and CLI.

## Install

```bash
pipx install "opendl-cli[mcp]"
# or: python -m pip install --user "opendl-cli[mcp]"
```

## Client Configuration (Claude Desktop, Cursor, OpenCode)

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

For authenticated local HTTP transport:

```bash
OPENDL_MCP_TOKEN="$TOKEN" opendl-mcp --http --port 8000 --allowed-roots ~/Downloads
```

## Capabilities

- **28 Tools:** `opendl_add`, `opendl_fetch`, `opendl_ls`, `opendl_status`, `opendl_pause`, `opendl_resume`, `opendl_cancel`, `opendl_pause_all`, `opendl_resume_all`, `opendl_cancel_all`, `opendl_refresh`, `opendl_job_edit`, `opendl_rm`, `opendl_purge_completed`, `opendl_limit`, `opendl_wait`, `opendl_queue_add`, `opendl_queue_ls`, `opendl_queue_rm`, `opendl_schedule_add`, `opendl_schedule_ls`, `opendl_schedule_toggle`, `opendl_schedule_rm`, `opendl_events`, `opendl_config`, `opendl_checksum`, `opendl_stats`, `opendl_version`.
- **8 Resources:** `opendl://version`, `opendl://config`, `opendl://jobs`, `opendl://jobs/{id}`, `opendl://jobs/{id}/file`, `opendl://queues`, `opendl://schedules`, `opendl://events`.
- **4 Prompts:** `download`, `download_and_summarize`, `batch_download`, `check_download`.

## Security Defaults

- **Internal HTTP(S) backend only by default** (`--allow-external-backends` required for `aria2`, `yt-dlp`, or `qBittorrent`).
- **Redacted DTOs:** relative paths only, no raw `meta`, no cookies, no credential-bearing URLs.
- **SSRF Guard:** enforces `http`/`https`, blocks private/loopback/link-local/metadata IPs, rejects embedded credentials and `file://`, and re-validates every HTTP redirect hop.
- **Immutable `origin_policy`:** persisted in SQLite on every MCP-created job/schedule and enforced across CLI, daemon, and scheduler processes.
- **Resource Caps:** defaults to max 8 connections, 5 retries, 4 concurrent jobs, 512 MiB per job, 2 GiB total root size, and 256 MiB free disk headroom.
