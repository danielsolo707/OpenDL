# Installation

OpenDL requires **Python 3.10+** for package installs, or **no Python at all** with portable binaries. The core engine, CLI, and Web Daemon have **zero third-party runtime dependencies**.

> **Package Name:** OpenDL is published on PyPI as **[`opendl-cli`](https://pypi.org/project/opendl-cli/)**. Installed commands are `opendl`, `opendl-mcp`, and `opendl-native-host`.

## 1. Recommended: PyPI (`pipx` or `pip`)

```bash
# Isolated install with all desktop extras (Rich TUI + MCP + yt-dlp):
pipx install "opendl-cli[all]"
opendl setup
opendl doctor
```

Or with `pip`:

```bash
# Core only (zero third-party dependencies):
python -m pip install --user opendl-cli

# Full desktop suite:
python -m pip install --user "opendl-cli[all]"
opendl setup
```

| Extra | Included Features |
| :--- | :--- |
| `opendl-cli` | Pure-stdlib core HTTP(S)/HLS engine + CLI + Web Dashboard + basic TUI |
| `opendl-cli[tui]` | Full-viewport clickable Rich TUI Control Center (`rich>=13`) |
| `opendl-cli[mcp]` | FastMCP AI-agent server (`fastmcp>=2`) |
| `opendl-cli[ytdlp]` | Video & audio extraction via `yt-dlp` |
| `opendl-cli[all]` | TUI + MCP + `yt-dlp` + Windows `tzdata` |

## 2. Helper Install Scripts

- **Windows (PowerShell):**
  ```powershell
  .\scripts\install.ps1 -Full
  ```
- **Linux / macOS:**
  ```bash
  ./scripts/install.sh --full
  ```

Both scripts install `opendl-cli`, configure `PATH`, run `opendl setup` (browser auto-wake registration), and run `opendl doctor`.

## 3. Portable Binaries (No Python Needed)

Download from [GitHub Releases](https://github.com/danielsolo707/OpenDL/releases) and verify against `SHA256SUMS`:

- `opendl-portable-windows-x64.zip`
- `opendl-portable-linux-x64.zip`
- `opendl-portable-macos-arm64.zip`

## 4. Install from Source

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL
python -m pip install -e ".[all,dev]"
opendl setup
python -m pytest -q
```

## Optional System Tools

- **`aria2c`** on `PATH` — enables BitTorrent (`magnet:`, `.torrent`), Metalink, and FTP downloads when `backend="auto"`.
- **`ffmpeg`** on `PATH` — enables lossless remuxing for HLS/M3U8 streams and media post-processing.
