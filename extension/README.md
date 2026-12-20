# OpenDL browser extension

Manifest V3 extension for Chrome/Chromium and Firefox (alpha — **not yet published on the Chrome Web Store, Edge Add-ons, or Firefox AMO**; install from the release zip or a local build below). Features:

- **Link & page context menus** (`Download with OpenDL` sends the originating page as `Referer`).
- **Dark Sea Glass popup** with live daemon status, real queue dropdown from `/api/queues`, quick **Auto-intercept** toggle, recent/active transfers strip, and a shortcut to the Web Dashboard.
- **FDM-style automatic download catching (ON by default)** — hands new `http(s)` downloads to OpenDL (`downloads` permission), pausing them during handoff so small files don't race to completion, and resuming automatically in the browser if OpenDL is offline or rejects the request (fail-open). Includes **Pause catching downloads from all sites** and **Don't catch downloads from this site** right in the popup.
- **URL validation & MV3 reliability**: only `http://` and `https://` URLs are forwarded, context menus clear cleanly before re-registering, and badge clears use an `alarms` fallback so a sleeping service worker cannot leave a stale badge.

The extension talks **directly to the local OpenDL daemon over loopback HTTP** (`http://127.0.0.1:1700` by default). It does not require Native Messaging registration; the optional `opendl native-host` command remains available only for custom integrations.

## Install

1. Start the daemon and dashboard: `opendl web` (dashboard opens and signs in automatically).
2. Copy the daemon token: `opendl token`.
3. Install the extension for your browser using one of the methods below.
4. Open the extension **Options**, paste the token, click **Test connection** to confirm, then **Save**.

### From release zips or a local build (recommended)

Release zips contain a `manifest.json` ready to load:

- `opendl-extension-chrome.zip`
- `opendl-extension-firefox.zip`

To build/stage them from this repository:

```bash
python scripts/build_extension.py
```

This creates `dist/extension/extension-chrome/`, `dist/extension/extension-firefox/`, and the two zips above.

- **Chrome / Chromium / Edge:** unzip `opendl-extension-chrome.zip` (or use `dist/extension/extension-chrome/`), open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and select the folder containing `manifest.json`.
- **Firefox:** open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on**, and select `manifest.json` from the unzipped Firefox package (or `dist/extension/extension-firefox/manifest.json`). For a permanent install, package/sign the zip through addons.mozilla.org or load it in Developer Edition with `xpinstall.signatures.required=false`.

Chrome and Firefox need different manifest background declarations, so the source folder keeps them separate as `manifest.chrome.json` and `manifest.firefox.json`; the build script copies the right one to `manifest.json` in each staged package.

## Options

- **Daemon URL** — loopback only (`127.0.0.1`, `localhost`, or `[::1]`).
- **Daemon token** — stored persistently in this extension's local browser storage (`storage.local`), never sent anywhere except your loopback daemon. Tokens saved by older versions in session storage are migrated automatically on first use.
- **Default queue** and **Default destination folder** — used by the popup and context-menu actions. The destination folder is optional; leave it blank to use OpenDL's default download folder.
- **Send Referer & browser headers** — enabled by default; passes `meta.browser_headers` and validated `http(s)` `Referer` headers to the local daemon (no `<all_urls>` cookie permission is requested).
- **Catch downloads from all sites** — enabled by default (FDM-style); hands new `http(s)` downloads to OpenDL (skipping the daemon's own origin, ignored domains/referrers, and files smaller than your minimum size threshold). If OpenDL is offline or rejects the request, the browser download resumes untouched.
- **Test connection** — tests the values currently typed in the form, even before saving.

## Security model

- The extension only connects to loopback daemon URLs (`127.0.0.1`, `localhost`, `[::1]`).
- The daemon token is sent only as an `Authorization: Bearer` header to that loopback daemon.
- Web pages cannot call the extension or read the token. The daemon still requires bearer authentication for API calls and CSRF checks for cookie-authenticated dashboard requests.
- Treat the daemon token as shell-level control. Do not paste it into websites or share it. Anyone with access to your browser profile's extension storage can read it, so keep your OS account secure.
