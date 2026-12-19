# OpenDL browser extension

Manifest V3 extension for Chrome/Chromium and Firefox. It adds **Download with OpenDL** to the link context menu and a popup for sending the current page or a pasted URL with a queue and optional destination folder.

## Install for development

1. Start OpenDL: `opendl web`
2. Copy the daemon token: `opendl token`
3. Chrome: open `chrome://extensions`, enable Developer mode, choose **Load unpacked**, and select this `extension/` directory.
4. Firefox: open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on**, and select `extension/manifest.json`.
5. Open the extension options, paste the token, save, and test the connection.

## Security model

- The extension only connects to loopback daemon URLs (`127.0.0.1`, `localhost`, `[::1]`).
- The daemon token is sent only as an `Authorization: Bearer` header to that loopback daemon.
- Token storage uses extension session storage when available; Firefox fallback uses extension local storage.
- Web pages cannot call the extension or read the token. The daemon still requires bearer authentication for API calls and CSRF checks for cookie-authenticated dashboard requests.
- Treat the daemon token as shell-level control. Do not paste it into websites or share it.
