# Welcome to OpenDL Wiki

**OpenDL** is a zero-dependency core download manager uniting a **Zero-Config Browser Extension**, a **Dark Sea Glass Web Dashboard**, a clickable **TUI Control Center**, a scriptable **CLI**, and a policy-scoped **MCP Server** for AI agents.

## Quick Navigation

- **[Installation](Installation)** — PyPI (`opendl-cli`), portable binaries, helper scripts (`install.ps1` / `install.sh`), and source builds.
- **[Browser Extension](Browser-Extension)** — Zero-config auto-wake for Chrome, Edge, Brave, and Firefox, instant Start Download dialog, and optional login-cookie forwarding.
- **[Web Dashboard & TUI](Web-Dashboard-and-TUI)** — Sea Glass themes (based on Daniel's **[sea-glass-ui](https://github.com/danielsolo707/sea-glass-ui)** design system), Smart Inspector, Snail Mode, bulk actions, and keyboard/mouse TUI reference.
- **[CLI Reference](CLI-Reference)** — Adding jobs, batch downloads, queues, schedules, proxies, rate limits, and checksum verification.
- **[MCP & AI Agents](MCP-AI-Agents)** — Connecting Claude Desktop, Cursor, or OpenCode with 28 tools, 8 resources, and SSRF/root-confinement guards.
- **[Security & Privacy](Security-and-Privacy)** — Trust boundary, encrypted SQLite credentials, Native Messaging origin pinning, and threat model.
- **[FAQ & Troubleshooting](FAQ-and-Troubleshooting)** — `opendl doctor`, common issues, and diagnostic commands.

## Architecture at a Glance

```text
Browser (Chrome / Edge / Brave / Firefox)
   │  downloads.onCreated → instant "Start Download" popup
   ▼
Native Messaging Host (`opendl native-host`)  ← auto-wakes daemon silently
   │
   ▼
Loopback Daemon (`http://127.0.0.1:1700`)  ◄──► Web Dashboard (Sea Glass UI)
   │                                       ◄──► TUI Control Center (`opendl`)
   │                                       ◄──► CLI (`opendl add/fetch/ls/...`)
   │                                       ◄──► MCP Server (`opendl-mcp`)
   ▼
SQLite WAL Store (`opendl.db`) + Pure-Stdlib Multi-Segment HTTP(S) / HLS Engine
   └── Optional Backends: aria2c (BitTorrent/FTP) · yt-dlp (Media) · qBittorrent
```

## License

OpenDL is released under the **[MIT + NO CLAUDE License (MITNC-1.0)](https://github.com/danielsolo707/OpenDL/blob/main/LICENSE)**.
