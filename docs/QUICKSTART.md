# OpenDL quickstart

OpenDL is distributed on PyPI as **`opendl-cli`** (the plain `opendl` PyPI name belongs to an unrelated project). The commands you run are still **`opendl`** and **`opendl-mcp`**.

## Install

### Option A — Python package (all platforms)

Requires Python 3.10 or newer. No third-party packages are needed for the core CLI/Web daemon.

```bash
# Full desktop feature set (Rich TUI + MCP server + yt-dlp helper)
pipx install "opendl-cli[all]"
# or, without pipx:
python -m pip install --user "opendl-cli[all]"
opendl doctor
```

Other extras: `opendl-cli[tui]`, `opendl-cli[mcp]`, `opendl-cli[ytdlp]`, `opendl-cli[dev]`.

On Windows, `scripts/install.ps1` checks for Python 3.10+, prefers `pipx` if present, falls back to `pip install --user`, adds the user `Scripts` folder to your **User PATH** automatically (pass `-NoPathUpdate` to skip, or `-Full` for `opendl-cli[all]`), and runs `opendl doctor`. On macOS/Linux, `scripts/install.sh` installs via `pipx` or a dedicated venv under `~/.local/share/opendl-venv`.

### Option B — Portable release zip (no Python needed)

Download the zip for your OS from the project's GitHub Releases page, verify it against the release `SHA256SUMS`, then unzip it:

- **Windows:** double-click `OpenDL-Web.bat`.
- **Linux / macOS:** run `./opendl-web.sh` (or `./opendl web`).

### Option C — Browser extension (optional)

Download `opendl-extension-chrome.zip` or `opendl-extension-firefox.zip` from GitHub Releases (or build them locally with `python scripts/build_extension.py`). See [extension/README.md](../extension/README.md) for load instructions.

### From a source checkout

```bash
python -m pip install -e ".[all,dev]"
python -m unittest discover -s tests -t .
```

## First run

```bash
opendl web
```

`opendl web` starts the local daemon on `http://127.0.0.1:1700/`, opens your default browser, and signs the dashboard in automatically with a single-use pairing link (valid for 2 minutes). If a browser cannot be opened, visit the printed URL and paste the token shown by `opendl token` into the sign-in box.

- On a headless machine or if the browser should not open: `opendl web --no-open` (or set `OPENDL_NO_BROWSER=1`).
- If OpenDL is already running on the same port, `opendl web` prints its URL and opens the running dashboard instead of crashing with a port conflict.
- If the dashboard asks for the token again later: run `opendl token` and paste it into the sign-in dialog. Browser sessions are held in memory and reset when the daemon restarts.
- To replace a token: `opendl token --new` (rotates the token of a running daemon automatically).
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
