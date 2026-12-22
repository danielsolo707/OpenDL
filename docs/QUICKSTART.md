# OpenDL quickstart

OpenDL is an early alpha published on PyPI as **[`opendl-cli`](https://pypi.org/project/opendl-cli/)** (the plain `opendl` PyPI name belongs to an unrelated project); the installed commands are **`opendl`** and **`opendl-mcp`**.

## Install from PyPI (all platforms)

Requires Python 3.10 or newer. No third-party packages are needed for the core CLI/Web daemon.

```bash
# Recommended isolated desktop install (Rich TUI + MCP server + yt-dlp)
pipx install "opendl-cli[all]"
opendl doctor

# Or with pip (core only = zero third-party dependencies):
# python -m pip install --user opendl-cli
# python -m pip install --user "opendl-cli[all]"
```

Other extras: `.[tui]`, `.[mcp]`, `.[ytdlp]`. You can also use the helper scripts `scripts/install.ps1` (Windows) or `scripts/install.sh` (Linux/macOS, pass `--full` for `[all]`).

### Portable builds & browser extension (GitHub Releases)

Download from **[OpenDL Releases](https://github.com/danielsolo707/OpenDL/releases)** and verify against `SHA256SUMS`:

- **Portable release zip (no Python needed):** unzip the archive for your OS (`windows-x64`, `linux-x64`, or `macos-arm64`) and run `OpenDL-Web.bat` (Windows) or `./opendl-web.sh` (Linux/macOS).
- **Browser extension:** download `opendl-extension-chrome.zip` or `opendl-extension-firefox.zip` from the release (or build locally with `python scripts/build_extension.py`). See [extension/README.md](../extension/README.md) for load instructions.

### Install from source (development)

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL
python -m pip install -e ".[all,dev]"
python -m unittest discover -s tests -t .
```

## First run

```bash
opendl web
```

`opendl web` starts the local daemon on `http://127.0.0.1:1700/` and opens your default browser. Opening `http://127.0.0.1:1700/` (or `localhost:1700`) in any browser on your machine signs in automatically with an `HttpOnly; SameSite=Strict` session cookie — no token copy-paste required. Remote (`--allow-remote`) daemons still require signing in with `opendl token` or a one-time pairing link.

- On a headless machine or if the browser should not open: `opendl web --no-open` (or set `OPENDL_NO_BROWSER=1`).
- If OpenDL is already running on the same port, `opendl web` prints its URL and opens the running dashboard instead of crashing with a port conflict.
- If you explicitly click **Sign Out** in Settings, OpenDL stays signed out until you sign back in with `opendl token` (or check **Settings → Daemon Token & Extension** in the TUI).
- **Zero-config browser extension (auto-wake, no token setup):** run `opendl setup` once (or let `install.ps1` / `install.sh` / `opendl web` do it automatically) and load the browser extension ([extension/README.md](../extension/README.md)). Clicking any download link in Chrome/Edge/Brave/Firefox will automatically wake OpenDL in the background and pop up the **Start Download** window immediately — no server to start manually and no token to copy-paste! Clicking **Dashboard** in the extension popup opens the Web Dashboard already signed in.
- To replace a token: `opendl token --new` (rotates the token of a running daemon automatically) or click **Rotate** in Dashboard Settings (auto-syncs an open paired extension).
- Open a downloaded file's location directly from the dashboard Inspector with **Open Folder** (local loopback daemon only).

## First download

```bash
opendl add https://example.com/file.zip
opendl ls
```

Or use the dashboard opened by `opendl web`. Run `opendl doctor` whenever setup, backend, token, disk, or permission problems appear.

## Where files go

- **Downloads** go to your system Downloads folder by default. Use `-o <folder>` or `--download-dir <folder>` to choose another download folder.
- **State** (SQLite database, daemon token, encryption key) always stays in your per-user state directory (`%LOCALAPPDATA%\OpenDL` on Windows, `~/Library/Application Support/OpenDL` on macOS, `$XDG_STATE_HOME/opendl` or `~/.local/state/opendl` on Linux) unless you pass `--db`. Setting `-o` never moves state into the download folder.
- **Auto-categorize** (sorting downloads into Movies/Music/etc. subfolders) is **off by default**. Enable it per command with `--categorize` or with the Settings toggle.

## Updates

```bash
opendl update
```

OpenDL never silently installs updates. Verify release SHA-256 checksums before upgrading.
