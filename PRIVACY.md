# Privacy

OpenDL is local-first. Downloads, queues, history, credentials, and state stay on your machine or on a server you control.

- No account is required.
- No telemetry is sent anywhere. Optional telemetry is off by default; when explicitly enabled with `OPENDL_TELEMETRY=1`, OpenDL only appends anonymous aggregate events to a local `telemetry.jsonl` file. It never records URLs, filenames, tokens, cookies, credentials, or free-form text, and it performs no network upload.
- Update checks contact GitHub only when you run `opendl update` or explicitly enable a future update-check setting. OpenDL does not silently self-update.
- The browser extension only talks to your loopback OpenDL daemon (`127.0.0.1`, `localhost`, `[::1]`). It does not send browsing history to OpenDL developers. Optional site cookie forwarding for login-gated downloads is off by default (`optional_permissions: ["cookies"]`), stays strictly on your machine, is encrypted at rest in SQLite, and is stripped across cross-origin redirects.
- If you expose the web dashboard beyond loopback, you are responsible for TLS, token secrecy, and network access control. A daemon token is effectively shell-level control.
