# OpenDL browser extension

Manifest V3 extension for Chrome/Chromium/Edge/Brave and Firefox (alpha — **not yet published on the Chrome Web Store, Edge Add-ons, or Firefox AMO**; install from the release zip or a local build below). Features:

- **Zero-config automatic background start (no token copy-paste, no manual server launch)** — uses WebExtensions Native Messaging (`com.opendl.native_host`) with a pinned Extension ID so clicking any download link in a freshly opened browser silently starts OpenDL in the background and authenticates automatically behind the scenes.
- **Instant "Start Download" dialog (ON by default)** — catches new `http(s)` downloads (`downloads` permission), pauses the browser download immediately, opens a clean Sea Glass **Start Download** window (editable filename, size, queue, save folder, optional cookies, `Enter` to start), and automatically resumes in the browser if you click **Use Browser**, close the window, or OpenDL is unavailable (fail-open).
- **One-click auto-signed-in Dashboard** — clicking **Dashboard** in the popup (or clicking any desktop notification) wakes OpenDL if sleeping and opens the Web Dashboard already signed in with a single-use `#pair=` link.
- **Clean, minimal FDM-style popup** — live status pill, **Pause catching downloads from all sites**, **Don't catch downloads from this site**, **Dashboard / Options / Help**, and recent/active transfers.
- **Optional site cookies & browser User-Agent forwarding** — strictly opt-in (`optional_permissions: ["cookies"]`, off by default) for downloads behind a browser login or Cloudflare challenge. Cookies are encrypted at rest in OpenDL's SQLite store, redacted from API/MCP responses, and stripped across cross-origin redirects.

## Install (Zero-Config)

1. Install OpenDL (`scripts/install.ps1`, `scripts/install.sh`, or `pipx install "opendl-cli[all]"` followed by `opendl setup` once — `opendl web` and `opendl tui` also register it automatically on first run).
2. Load the extension in your browser from the release zip (`opendl-extension-chrome.zip` or `opendl-extension-firefox.zip`) or build locally with `python scripts/build_extension.py`:
   - **Chrome / Chromium / Edge / Brave:** unzip `opendl-extension-chrome.zip`, open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and select the folder containing `manifest.json`.
   - **Firefox:** open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on**, and select `manifest.json` from the unzipped Firefox package.
3. Done! Click any download link on any site — OpenDL wakes automatically in the background and pops up the **Start Download** dialog immediately.

*(No token copying, no port configuration, and no need to open a terminal first.)*

## Options

- **Catch downloads from all sites** — enabled by default; hands new `http(s)` downloads to OpenDL (skipping the daemon's own origin, ignored domains/referrers, and files smaller than your minimum size threshold).
- **Show Start Download window before downloading** — enabled by default (IDM/FDM-style). Turn off for instant silent catching without a prompt.
- **Show desktop notifications** — enabled by default; click a notification to open the signed-in Dashboard.
- **Default queue** and **Default destination folder** — leave blank to use OpenDL's default Downloads folder.
- **Send Referer & browser headers** — enabled by default.
- **Forward site cookies (for logged-in downloads)** — off by default; enabling requests the optional browser `cookies` permission for login-gated / Cloudflare downloads.
- **Advanced: Manual connection** — collapsed section for custom ports or manual setups without Native Messaging.

## Security model

- **Network destination:** The extension only sends API requests to your local loopback OpenDL daemon (`127.0.0.1`, `localhost`, `[::1]`) or via Native Messaging (`com.opendl.native_host`).
- **Required browser permissions (transparently documented):**
  - `host_permissions` includes `http://127.0.0.1/*`, `http://localhost/*`, `http://[::1]/*` (to talk to the local daemon) plus `http://*/*` and `https://*/*` (along with `scripting` and the top-frame `overlay_dialog.js` content script) solely to show the in-page **Start Download** modal when intercepting a download.
  - `content_pair.js` is restricted strictly to loopback origins (`127.0.0.1`, `localhost`, `[::1]`).
- Native Messaging (`com.opendl.native_host`) only accepts messages from OpenDL's pinned Extension IDs (`ijofdlbojjpfamclmhflephombbminbh` on Chromium browsers, `opendl@danielsolo707.github.io` on Firefox) and talks strictly to the local loopback daemon.
- Site cookie forwarding is strictly opt-in via browser `optional_permissions` (`cookies`), encrypted at rest in SQLite (`enc:v1:`), redacted from API/MCP responses, and stripped on cross-origin redirects.

For store-review details and permission justifications, see [STORE_SUBMISSION.md](STORE_SUBMISSION.md).
