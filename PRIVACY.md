# Privacy

OpenDL is local-first. Downloads, queues, history, credentials, and state stay on your machine or on a server you control.

- No account is required.
- No telemetry is sent anywhere. Optional telemetry is off by default; when explicitly enabled with `OPENDL_TELEMETRY=1`, OpenDL only appends anonymous aggregate events to a local `telemetry.jsonl` file. It never records URLs, filenames, tokens, cookies, credentials, or free-form text, and it performs no network upload.
- Update checks contact PyPI (with GitHub Releases fallback) only when you run `opendl update` or explicitly allow daily notify-only checks. Set `OPENDL_NO_UPDATE_CHECK=1` to disable update checks completely. OpenDL never silently self-updates.
- The browser extension only transmits download metadata to your local loopback OpenDL daemon (`127.0.0.1`, `localhost`, `[::1]`). It requests `http://*/*` and `https://*/*` host access, `scripting`, and a top-frame `overlay_dialog.js` content script solely to display the local **Start Download** overlay dialog on web pages when you click a download link; it does not send browsing history or page content to OpenDL developers or any third party. Optional site cookie forwarding for login-gated downloads is off by default (`optional_permissions: ["cookies"]`), stays strictly on your machine, is encrypted at rest in SQLite, and is stripped across cross-origin redirects.
- If you expose the web dashboard beyond loopback, you are responsible for TLS, token secrecy, and network access control. A daemon token is effectively shell-level control.
