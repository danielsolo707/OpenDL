# OpenDL browser extension

Manifest V3 extension for Chrome/Chromium and Firefox (alpha — **not yet published on the Chrome Web Store, Edge Add-ons, or Firefox AMO**; install from the release zip or a local build below). It adds **Download with OpenDL** to the link context menu and a popup for sending the current page or a pasted URL with a queue and optional destination folder.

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
- **Test connection** — tests the values currently typed in the form, even before saving.

## Security model

- The extension only connects to loopback daemon URLs (`127.0.0.1`, `localhost`, `[::1]`).
- The daemon token is sent only as an `Authorization: Bearer` header to that loopback daemon.
- Web pages cannot call the extension or read the token. The daemon still requires bearer authentication for API calls and CSRF checks for cookie-authenticated dashboard requests.
- Treat the daemon token as shell-level control. Do not paste it into websites or share it. Anyone with access to your browser profile's extension storage can read it, so keep your OS account secure.
