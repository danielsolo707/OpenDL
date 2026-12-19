# OpenDL quickstart

OpenDL is an early alpha: it is **not on PyPI yet** and there is **no GitHub Release yet**, so install from source today. When published, the distribution name will be **`opendl-cli`** (the plain `opendl` PyPI name belongs to an unrelated project); the commands you run are **`opendl`** and **`opendl-mcp`** either way.

## Install from source (all platforms)

Requires Python 3.10 or newer. No third-party packages are needed for the core CLI/Web daemon.

```bash
git clone https://github.com/danielsolo707/OpenDL.git
cd OpenDL

# Full desktop feature set (Rich TUI + MCP server + yt-dlp helper)
python -m pip install -e ".[all]"
opendl doctor

# Or core only, zero third-party dependencies:
# python -m pip install -e .
```

Other extras: `.[tui]`, `.[mcp]`, `.[ytdlp]`, `.[dev]` (for example `python -m pip install -e ".[all,dev]"` to also run the test suite: `python -m unittest discover -s tests -t .`).

### Browser extension (optional)

Build the Chrome/Firefox zips locally with `python scripts/build_extension.py`. See [extension/README.md](../extension/README.md) for load instructions.

### Coming soon (not available yet)

- **PyPI:** `pipx install "opendl-cli[all]"` once `opendl-cli` is published. The `scripts/install.sh` / `scripts/install.ps1` helpers target that future install.
- **Portable release zip (no Python needed):** download the zip for your OS from GitHub Releases, verify it against the release `SHA256SUMS`, then unzip and run `OpenDL-Web.bat` (Windows) or `./opendl-web.sh` (Linux/macOS).
- **Extension zips** on GitHub Releases.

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
