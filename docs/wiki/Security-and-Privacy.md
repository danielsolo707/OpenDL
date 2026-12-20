# Security & Privacy

OpenDL is **local-first**: no account, no cloud sync, and no outbound telemetry.

## Privacy Guarantees

- **Zero Telemetry by Default:** optional telemetry is off by default; when explicitly enabled with `OPENDL_TELEMETRY=1`, it writes anonymous local-only aggregate counts to `telemetry.jsonl` with zero network upload and never logs URLs, filenames, tokens, cookies, or credentials.
- **No Silent Self-Updates:** `opendl update` checks GitHub only when you run it explicitly.
- **Loopback-Only Extension:** required `host_permissions` and `content_scripts` are strictly restricted to `127.0.0.1`, `localhost`, and `[::1]`. Optional site cookie forwarding is off by default (`optional_permissions: ["cookies"]`).

## Security Architecture

- **Daemon Trust Boundary:**
  - Binds exclusively to `127.0.0.1` by default (`SO_EXCLUSIVEADDRUSE` on Windows). Non-loopback binds are refused unless **both** TLS (`--cert`/`--key`) and `--allow-remote` are supplied.
  - Web Dashboard uses `HttpOnly; SameSite=Strict` session cookies with `X-OpenDL-CSRF: 1` + same-origin `Origin` checks, per-request nonce CSP, and never persists tokens in `localStorage` or `?token=` query strings.
  - `POST /api/token_reveal` and `POST /api/auth/mint_pair` are strictly loopback-only (`403` when `--allow-remote` or non-loopback).
  - Queue shell hooks and raw `aria2_args` return `403` unless `--allow-exec-hooks` is explicitly passed.
- **Native Messaging Pinning:**
  - `com.opendl.native_host` restricts `allowed_origins` / `allowed_extensions` to OpenDL's pinned Extension IDs (`ijofdlbojjpfamclmhflephombbminbh` for Chromium browsers and `opendl@danielsolo707.github.io` for Firefox) and forwards only an explicit allowlist of commands to loopback daemons.
- **Credentials & Cookies at Rest (`opendl/core/secrets.py`):**
  - Stored domain passwords/cookies, credential-bearing proxy URLs, and per-job forwarded browser cookies are encrypted before writing to SQLite (`enc:v1:` HKDF-SHA256 + HMAC-SHA256-CTR + Encrypt-then-HMAC-SHA256 with per-field/per-job AAD).
  - Master keys are protected by Windows DPAPI (`CryptProtectData`), macOS/Linux OS keyring, or owner-only `0600` `.opendl.key`.
  - Per-job cookies are redacted from `Job.to_dict()` and API/MCP responses and stripped across cross-origin redirects.
- **Checksum Quarantine & Path Confinement:**
  - Directory traversal and symlink escapes are blocked. Failed checksum verifications quarantine files to `<dest>.quarantine.<ts>.<hex>` instead of silently deleting them.

## Reporting Vulnerabilities

Please report suspected vulnerabilities privately through GitHub Security Advisories or open a minimal issue requesting a private channel without posting exploit details or secrets.
