# Browser Extension

OpenDL's Manifest V3 browser extension provides an **IDM/FDM-style zero-config download flow** for **Chrome, Edge, Brave, Chromium, and Firefox**.

## How It Works (Zero-Config Auto-Wake)

1. You open your browser and click any download link — **even if OpenDL is completely closed**.
2. The extension pauses the browser's download immediately and pops up OpenDL's **Start Download** window (`Enter` to start, `Esc` to let the browser handle it).
3. In the background, OpenDL's **Native Messaging Host** (`com.opendl.native_host`) silently launches the local daemon (`127.0.0.1:1700`) with no terminal window and syncs authentication automatically — **no manual server startup and no token copy-paste**.
4. Clicking **Start Download** transfers the file to OpenDL and removes the paused browser download. If OpenDL cannot be reached, the browser download resumes untouched (**fail-open**).
5. Clicking **Dashboard** in the extension popup (or clicking a desktop notification) opens the Sea Glass Web Dashboard **already signed in**.

## Setup (2 Steps)

### Step 1: Register Browser Auto-Wake (once)

If you installed with `install.ps1` / `install.sh` or ran `opendl web` / `opendl tui`, this is already done. Otherwise run:

```bash
opendl setup
```

This registers `com.opendl.native_host` for Chrome, Edge, Brave, Chromium, and Firefox in your user profile (no admin privileges required).

### Step 2: Load the Extension

Download `opendl-extension-chrome.zip` or `opendl-extension-firefox.zip` from [GitHub Releases](https://github.com/danielsolo707/OpenDL/releases) (or build from source with `python scripts/build_extension.py`).

- **Chrome / Edge / Brave / Chromium:**
  1. Unzip `opendl-extension-chrome.zip`.
  2. Open `chrome://extensions` (or `edge://extensions` / `brave://extensions`).
  3. Enable **Developer mode**, click **Load unpacked**, and select the unzipped folder.
  4. The extension uses a pinned public key (`ijofdlbojjpfamclmhflephombbminbh`) so it connects automatically on first click.
- **Firefox:**
  1. Unzip `opendl-extension-firefox.zip`.
  2. Open `about:debugging#/runtime/this-firefox`.
  3. Click **Load Temporary Add-on** and pick `manifest.json`.

## Downloads Behind a Login or Cloudflare

For privacy, the extension requests **no site-cookie permissions** by default. If you download from sites that require a browser session cookie (e.g., private file hosts or Cloudflare-protected pages):

1. Click the OpenDL extension icon → **Options**.
2. Enable **Forward site cookies (for logged-in downloads)** and approve the browser's optional `cookies` prompt.
3. Click **Save settings**.

Forwarded cookies are sent only to your local loopback daemon, encrypted at rest in SQLite (`enc:v1:`), redacted from API/MCP outputs, and automatically stripped on cross-origin redirects.

## Popup Controls

- **Pause catching downloads from all sites** — temporarily lets your browser handle all downloads.
- **Don't catch downloads from this site** — adds/removes the current tab's domain (also matches CDN links via `Referer`).
- **Dashboard** — wakes OpenDL if sleeping and opens the Web Dashboard already signed in.
- **Options** — configure instant download vs Start Download dialog, notifications, minimum size threshold, ignored domains, default queue/folder, and optional cookie forwarding.
