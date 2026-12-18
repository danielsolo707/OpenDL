# Changelog

## Unreleased

- Added `opendl doctor` first-run diagnostics.
- Added explicit `opendl update` release checking without silent self-update.
- Added opt-in, local-only telemetry foundation (off by default, no upload).
- Added a Manifest V3 browser extension for sending links to the local daemon.
- Added privacy, security, quickstart, MCP, extension, FAQ, and support documentation.

All notable changes to OpenDL are documented in this file.

## [0.1.0] - 2026-12-19 (Public Alpha)

> **Status:** Early public alpha (`0.1.0`). Core pure-stdlib HTTP(S)/HLS engine,
> SQLite WAL persistence, CLI, Web Dashboard, TUI, and MCP server are tested
> locally against embedded servers. External backends (`qBittorrent`, `aria2c`,
> `yt-dlp`) are optional integrations and require manual verification against
> real upstream services.

### Added
- **Pure-stdlib HTTP(S) Core Engine (`opendl/engine/http.py`, `opendl/core/`)**
  - Speculative lazy section ramp-up (`1 -> 2 -> ... -> N`) with open-ended `Range: bytes=<start>-`, commit-on-206 parent compaction, over-read buffer trimming, adjacent finished span coalescing, and silent ramp-halt on `429`/`503` without interrupting the active stream.
  - Warm probe-to-download stream handoff (supports single-use signed URLs in 1 `GET`).
  - Smart permanent error fail-fast (`400/401/403/404/405/410/451` and `ENOSPC`/`EROFS`/`EISDIR`/`ENAMETOOLONG`), `Retry-After` backoff parsing, and `Last-Modified` resume integrity validation.
  - Decoupled `AsyncFileWriter` with bounded backpressure, contiguous write coalescing, 50ms-latency-adaptive chunked background preallocation, and preallocation-aware sliding-window split placement.
  - Global 4-tier `ConnectionGovernor` enforcing per-`(host, port)` and global total connection limits across all concurrent jobs.
  - True parallel multi-mirror byte-range downloads with ETag/size/checksum verification and automatic failover.
  - Browser-fidelity `Sec-Fetch-*` header derivation (`build_browser_headers`), `POST` download support (RFC 9110 redirect downgrade semantics), pre-download free disk-space & writability guard, and late post-redirect / `Content-Disposition` duplicate detection.
- **Native HLS/M3U8 Engine (`opendl/engine/hls.py`)**
  - Pure-stdlib `#EXTM3U` master & media playlist parser, automatic highest-bandwidth variant selection, `#EXT-X-MAP` init segments, `#EXT-X-BYTERANGE`, concurrent resumable segment downloads through OpenDL's rate limiter, proxy, and redirect guard, plus optional lossless `ffmpeg` remux.
- **Operational Controls & Interfaces**
  - Traffic Usage Profiles (`high` / `medium` / `low` / `snail`) and 1-click **Snail Mode** remembering and restoring prior mode & limits across Core, CLI (`opendl snail`, `opendl mode`), Daemon (`POST /api/snail`), and Web Dashboard.
  - Cross-platform zero-dependency OS sleep inhibitor (`opendl/core/power.py`: Windows `SetThreadExecutionState`, macOS `caffeinate`, Linux `systemd-inhibit`) supporting `off` / `active` / `non_resumable` modes.
  - Browser extension Native Messaging stdio host (`opendl native-host`, `opendl/web/native_host.py`) with 4-byte LE length-prefixed JSON framing forwarding an allowlisted command set to the local loopback daemon using Bearer auth.
  - Dark Sea Glass Web Dashboard (`opendl web`), interactive Rich/plain TUI Control Center (`opendl tui`), unified CLI (`opendl`), and FastMCP server (`opendl-mcp`: 28 tools, 8 resources, 4 prompts).

### Security & Hardening
- Daemon trust boundary: loopback-only default bind, TLS + `--allow-remote` gate for non-loopback binds, HttpOnly `SameSite=Strict` browser session cookies (`POST /api/auth/login`) with `X-OpenDL-CSRF: 1` + same-origin checks, no `?token=` query auth, live token rotation, `--allow-exec-hooks` gate for queue shell hooks and raw `aria2_args`, and nonce-gated CSP.
- MCP agent boundary: internal `http` backend only by default (`--allow-external-backends` opt-in), persistent immutable `origin_policy` across processes, SSRF scheme/IP/redirect guard, path sandboxing, redacted DTOs, and per-job/total/free-disk caps.
- Credentials at rest (`opendl/core/secrets.py`): pure-stdlib HKDF-SHA256 + HMAC-SHA256-CTR + Encrypt-then-HMAC-SHA256 (`enc:v1:`) with domain/field AAD, Windows DPAPI / OS keyring / `0600` `.opendl.key` or `OPENDL_MASTER_KEY`, refusal to silently overwrite corrupted key files (`SecretKeyError`), rollback on interrupted migration, and handling of `#`-containing passwords in `url_has_credentials`/`redact_url`.
- Checksum verification quarantines mismatched files (`<dest>.quarantine.<hash>`) instead of deleting them.

### Quality & CI
- Zero-dependency core verified in clean wheel builds (`dependencies = []`).
- Core-only test suite runs dependency-free (`python -m unittest discover -s tests -t .`) with zero errors (optional-extra tests skip cleanly).
- Configured high-signal `ruff` rule set in `pyproject.toml` (0 findings) and `mypy` baseline CI gate (`scripts/check_mypy_baseline.py`, `.mypy-baseline.json`) enforcing 0 errors across all 19 security-critical and core modules.
- Clean 2-venv wheel/sdist build + `--no-deps` install verification in GitHub Actions CI.
