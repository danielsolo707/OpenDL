# Changelog

All notable changes to OpenDL are documented in this file.

## [Unreleased]

### Fixed
- **`opendl wait` is no longer silent:** it prints a clear success confirmation when every waited download completed, and a what/why/next-step error (exit code 1) when a waited job is missing, paused, cancelled, or failed. Remote-daemon `wait` now also returns failure for unknown job ids, matching local behavior.
- **README test count reconciled:** badge and Testing section now both state the real suite size (331 tests).

## [0.1.3] - 2026-12-22 (Sea Glass Bottom Dock, Release Hardening, Localhost Auto-Auth & CI/PyPI Fixes)

### Added
- **FDM-style Sea Glass Bottom Inspector Dock & High-Density 2D Block Map:**
  - Replaced the right drawer with a clean, resizable Sea Glass Bottom Inspector Dock (`Overview · Progress · Connections · Events`) featuring a pure Canvas 2D high-density block map (`opendl/web/static/progress_map.js`, `dock.js`, `dock.css`) with specular cell gleam, live pulse animations, per-cell byte-range/connection tooltips, and unknown-size dynamic streaming blocks (never stuck at `0%` on chunked/GitHub archive downloads).
  - Unified live transfer telemetry (`opendl/core/transfer.py`) across multi-segment HTTP, single-stream, unknown-size streaming, HLS segments, and BitTorrent `bitfield` pieces, exposed via `/api/jobs/{id}` and `/api/snapshot`.
  - Plain-language error classifier (`opendl/core/errors.py`) with actionable next steps, plus one-click **Update Link** (`POST /api/refresh`) that preserves `.part` resume data on expired signed URLs.
  - Orphaned temp-file scanner & cleaner (`GET /api/orphans`, `POST /api/orphans/cleanup`, Settings UI) for leftover `.part` / `.opendl` / `.hls-parts` files.
- **Sea Glass UI Polish (Web Dashboard & Terminal TUI):**
  - Custom **Sea Glass checkboxes** across all tables and modals, category-tinted **Sea Glass file icon badges** (`.file-ico`), unified frosted input/select/card specular rims, and Light-theme contrast fixes.
  - Upgraded the Rich TUI Control Center (`opendl/tui/widgets.py`, `views.py`, `modals.py`, `app.py`) to **6 Sea Glass TrueColor themes** matching the Web Dashboard (`abyssal`, `obsidian`, `amethyst`, `volcanic`, `lunar`, `seaglass`; press `[g]` to cycle), layered glass surfaces, Sea Glass status pills, gradient progress bars, and a 4-tab FDM-style Inspector (`Overview · Progress · Conns · Events`).
- **Seamless Localhost Browser Auto-Auth:** Opening `http://127.0.0.1:1700/` (or `localhost`) in any browser on a local-only loopback daemon automatically sets an `HttpOnly; SameSite=Strict` session cookie without prompting for a token, guarded by loopback peer IP, loopback `Host` header (blocks DNS rebinding), `Sec-Fetch-*` cross-site checks, explicit Sign Out (`opendl_logged_out=1`), and disabled on `--allow-remote` daemons.

### Fixed
- **22 Public-Release Engine & Resilience Fixes:**
  - Atomic `.opendl` flush ordering (never commits resume metadata if disk flush fails), `.part` preservation across `refresh()` URL changes, captive-portal/login HTML guard before writing `.part`, transparent `gzip`/`deflate` stream handling, per-span stall/slow-tail watchdog, offline/sleep-wake `waiting_network` backoff without burning retry budget, live `Single -> Multi` upgrade via warm stream handoff, redirect-scoped cookie jar + loop detection, periodic free-space checks during unknown-size streaming, weak/per-POP ETag tolerance + clean `200 OK` fallback, genuine 0-byte file completion (`416 bytes */0`), IRI/IDNA normalization + Happy Eyeballs fast IPv4/IPv6 fallback, explicit `HTTP 407` proxy auth detection, RFC 5987/2047 `Content-Disposition` + MIME extension inference, Windows `MAX_PATH` protection + exponential Defender/AV lock retry (`WinError 32`), Linux `posix_fallocate` for large files, late-rename destination collision reservation, HLS `#EXT-X-ENDLIST` live detection & progress estimate, `aria2c` live speed-limit/Snail hook + bitfield telemetry, and Windows `taskkill /T /F` process-tree cleanup for `yt-dlp`/`ffmpeg`.
  - Fixed Web Dashboard Dropzone drag-and-drop bugs (`.torrent` staging, `.txt` batch files, duplicate check, and full-viewport overlay edge cases).
  - **TUI Drop Zone fixes:** Windows drag-hover overlay now appears while a file/link is dragged over the terminal (before release, no need to press `D` first), POSIX bracketed-paste drops reliably open the New Download modal, duplicate downloads are detected in the modal before confirming, and completed jobs whose file was deleted or moved show a clear `missing` status with a Re-download action.
  - **Dark Sea Glass attribution:** README and wiki now credit Dark Sea Glass as Daniel's own design language and link the [sea-glass-ui](https://github.com/danielsolo707/sea-glass-ui) reference repository.
  - Guarded optional `rich` import in `tests/test_transfer_telemetry.py` with `_HAS_RICH` so core-only (`--no-deps`) `unittest discover` passes cleanly across all CI platforms.
  - Corrected author name spelling to `Daniel Soleimani` in `LICENSE`, `pyproject.toml`, and metadata tests.

---

## [0.1.2] - 2026-12-21 (Fresh-User UX, Setup/Autostart, Uninstall, Work-Stealing & PyPI Fixes)

### Added
- **Interactive & non-interactive setup wizard (`opendl setup`):** Asks short questions with sane defaults (autostart off, optional extras yes while noting Web Dashboard is already in base, OS Downloads folder, update preference `notify`), supports `--yes`/`-y`, non-TTY defaults (safe for `curl | sh` and CI), `--reset`, guarded extras installation across `frozen`/`pipx`/`uv`/`venv`/PEP 668, persists choices in SQLite for `opendl doctor`, and prints a ready-to-copy MCP client JSON snippet.
- **Optional OS-native daemon autostart (`opendl autostart enable|disable|status`):** Separate from `opendl service` (MCP HTTP port 8000); uses systemd user units (Linux), LaunchAgents (macOS), or Task Scheduler XML (Windows) bound strictly to `127.0.0.1` with no embedded secrets. Measured idle footprint on Windows/Python 3.14: `23.86 MB` private RAM (`37.17 MB` working set), `0%` idle CPU.
- **Clean uninstall (`opendl uninstall`):** Stops the running daemon, removes OS autostart service and browser native-messaging manifests, optionally purges state (`--purge-state`, protected against accidental non-TTY deletion), supports `--dry-run`, and prints the exact final `pip`/`pipx`/`uv uninstall opendl-cli` command.
- **Structured user-facing error/success formatting & daemon log:** Added `format_user_error(what, why, next_step)` and `format_user_success` in `opendl/core/errors.py`, friendly CLI unknown-command suggestions, bounded `daemon.log` with `doctor` health checks (`download_dir`, `daemon`, `daemon_log`, `autostart`, `browser_integration`, `setup_preferences`, `updates`).
- **Extension store submission checklist (`extension/STORE_SUBMISSION.md`):** Permission justifications (`downloads`, `http://*/*`, `https://*/*`, `scripting`, `overlay_dialog.js`, `nativeMessaging`, optional `cookies`), AMO `data_collection_permissions`, and companion-app wording.

### Fixed
- **`opendl add` silent queueing:** Now prints `Destination:`, reports a running daemon's PID/URL, transparently auto-starts the daemon in interactive TTY mode (reusing `_spawn_background_daemon`), and prints a clear what/why/next-step message pointing to `opendl wait` / `opendl server start` in non-TTY/CI/`--no-start` mode without leaking orphan processes.
- **`opendl web` URL output:** Always prints `Dashboard: http://...`, `Downloads:`, and `log file:` even when `webbrowser.open()` succeeds.
- **OS-real default Downloads folder:** Resolves Windows Known Folder (`SHGetKnownFolderPath`), POSIX `XDG_DOWNLOAD_DIR` / `user-dirs.dirs`, `OPENDL_DOWNLOAD_DIR`, and `~/Downloads` before falling back to `<state_dir>/Downloads`.
- **No silent browser-manifest registration:** Removed silent `ensure_native_host_registered()` calls from `opendl web` / `opendl tui`; setup owns registration explicitly.
- **HTTP segmentation work-stealing (`opendl/engine/http.py`):** Selects split targets by highest ETA (`bytes_left / throughput`) instead of only largest remaining bytes, prevents single transient speculative misses/catch-ups from permanently halting ramp-up, and verifies contiguous non-overlapping span coverage before finalization (`4.11x` measured speedup on a 4-conn throttled 1 MiB server, SHA-256 verified).
- **`opendl update` prerelease bug & guarded upgrade:** Queries PyPI JSON API (with GitHub `/releases` fallback handling prereleases instead of `/releases/latest` 404), adds `OPENDL_NO_UPDATE_CHECK=1`, daily cache, and `opendl update --install` with active-download guard, daemon restart, and rollback.
- **PyPI rendering & metadata:** Switched `README.md` screenshots to absolute `https://raw.githubusercontent.com/danielsolo707/OpenDL/main/docs/screenshots/...` URLs (and relative doc links to GitHub URLs), updated author to `Daniel Soleimany`, led PyPI description/keywords with MCP & AI agents, updated test count (`304`), updated stale `CHANGELOG.md` line, reconciled extension permission descriptions in `PRIVACY.md` / `extension/README.md`, and restored `100755` executable bits on `scripts/install.sh`, `scripts/release_checksums.py`, and `scripts/run_colab_tests.sh`.

---

## [0.1.1] - 2026-12-21 (Browser Integration, Pairing & TUI Port Fixes)

### Fixed
- **TUI ↔ Browser Extension port mismatch:** Starting **Local Web Dashboard** from inside the TUI (`opendl/tui/app.py`) previously bound a random ephemeral port (`0`), causing the browser extension (`http://127.0.0.1:1700`) to fail to connect. It now binds canonical port `1700` (`DEFAULT_DAEMON_PORT`) first and only falls back to an ephemeral port if `1700` is already in use.
- **Token discoverability in Web Dashboard & TUI:**
  - Dashboard Settings **Copy** / **Show** now fetch the active token safely via loopback-only, CSRF-protected `POST /api/token_reveal` instead of forcing users to rotate the token or hunt for `opendl token` in a terminal.
  - Added a **Daemon Token & Extension** row and modal in TUI Settings showing the active daemon URL, full bearer token, clipboard copy actions (`[y]` token, `[u]` URL), and one-key Dashboard launch (`[o]`) with automatic `#pair=` sign-in.
- **Native Messaging `add` origin bug (`opendl/web/native_host.py`):** Fixed `handle_native_request` sending `meta.origin="browser-extension"` (which `/api/add` rejected with `400`); it now sends `origin="web"` + `actor="browser-extension"` and properly forwards `referer`, `cookie`, `user_agent`, and `dest_dir`.
- **Extension popup active-status sorting:** Fixed `extension/popup.js` checking `"downloading"` instead of OpenDL's `"active"` job status when prioritizing active transfers.

### Added
- **Zero-Config Browser Extension Auto-Wake & Instant Start Download (IDM/FDM-style):**
  - Pinned a deterministic Chrome/Edge/Brave Extension ID (`ijofdlbojjpfamclmhflephombbminbh`) via a public manifest `"key"` alongside Firefox's fixed Gecko ID, and added `nativeMessaging` support so the browser extension silently starts the OpenDL daemon (`CREATE_NO_WINDOW`) and authenticates behind the scenes with **zero manual token setup**.
  - Added `opendl setup` (also run automatically by `scripts/install.ps1`, `scripts/install.sh`, and on first launch of `opendl web`/`opendl tui`) plus dedicated `opendl-native-host` console script to register Chrome, Edge, Brave, Chromium, and Firefox in one step.
  - Enabled the Sea Glass **Start Download** dialog (`extension/confirm.html` + `confirm.js`) by default with `Enter` shortcut, live background wake status, real default folder, queue selector, cookies toggle, and fail-open browser resume.
  - Added `POST /api/auth/mint_pair` (loopback + Bearer only) and native host `ensure_daemon` / `dashboard_url` commands so clicking **Dashboard** from the extension opens the Web Dashboard **already signed in**.
  - Removed the manual URL form ("Send link manually") and token-prompt friction from `extension/popup.html` for a minimal FDM-style popup; manual daemon URL/token fields remain tucked under Options → Advanced.
- **1-Click Browser Extension Pairing (fallback for manual setups):**
  - Loopback-only content script (`extension/content_pair.js`) detects the OpenDL Web Dashboard (`127.0.0.1`, `localhost`, `[::1]`) and pairs both the exact daemon URL/port and bearer token in one click from the Dashboard. Rotating the token in the Dashboard also auto-syncs an open paired extension.
- **Optional site cookie & browser User-Agent forwarding:**
  - Added opt-in `optional_permissions: ["cookies"]` in Chrome/Firefox MV3 manifests (off by default, keeping required `host_permissions` strictly loopback-only) so login-gated and Cloudflare-protected downloads succeed in OpenDL.
  - Per-job `meta.cookie` values are encrypted at rest in SQLite (`enc:v1:` with per-job AAD), redacted from `Job.to_dict()` / API / MCP DTOs (`has_cookie: true`), and stripped across cross-origin redirects.
- **Desktop Notifications:**
  - Added native desktop notifications on download start/fallback (clicking opens the signed-in Dashboard).

---

## [0.1.0] - 2026-12-20 (Public Alpha)

> **Status:** Early public alpha (`0.1.0`). Core pure-stdlib HTTP(S)/HLS engine,
> SQLite WAL persistence, CLI, Web Dashboard, TUI, and MCP server are tested
> locally against embedded servers. External backends (`qBittorrent`, `aria2c`,
> `yt-dlp`) are optional integrations and require manual verification against
> real upstream services.

### License & Release Preparation
- **Adopted `MITNC-1.0` (`LicenseRef-MITNC-1.0`, [MIT + NO CLAUDE](LICENSE)):** OpenDL is free to use, modify, redistribute, and sell by everyone **except** Anthropic, PBC (its affiliates, personnel acting for it, crawlers, and models/training pipelines). This change protests Anthropic's contradictory policies — specifically its December 18, 2026 decision to restrict public users from LLM pretraining research starting with its next Opus model while keeping internal research unrestricted. Because of the entity exclusion, `MITNC-1.0` is source-available rather than OSI-approved open source.
- Updated `README.md` badge and License section to match `LICENSE` and `pyproject.toml` and explain the rationale and non-OSI classification transparently.
- Fixed a flaky timing assertion in `tests/test_regressions.py` (`test_capped_206_and_fast_sibling_abort_and_probe_retry`) that intermittently failed on busy `macos-latest` CI runners (using `time.monotonic()` with a 4.5s slow sibling and a 2.5s fast-abort bound).
- Hardened `scripts/build_binaries.py` to bundle `fastmcp` only into `opendl-mcp` (and `rich` only into `opendl`), avoiding bloated CLI binaries, and to collect `yt_dlp` submodules/data when present.
- Added generated PNG icons (`16`, `48`, `128`) and manifest entries for the Chrome/Firefox MV3 browser extension (`extension/`), and updated `scripts/build_extension.py` to package and validate them.
- Updated `.github/workflows/release.yml` to mark alpha/pre-release tags (including `v0.*` and `-alpha`/`-beta`/`-rc`) with `--prerelease` on GitHub Releases, and upgraded both `ci.yml` and `release.yml` to Node.js 24-native `actions/checkout@v6` and `actions/setup-python@v6`.
- Removed duplicate full test execution in `.github/workflows/ci.yml` (now runs `pytest -q` once with full extras and `unittest` in the core-only clean wheel venv).
- Upgraded `scripts/install.sh` for parity with `scripts/install.ps1` (Python 3.10+ version check, `--full` flag for `opendl-cli[all]`, and `--help`).

### Packaging, Productization & Fixes
- Fixed the mypy type error in the daemon pairing state (`opendl/web/daemon.py`) that turned CI red on every platform before tests could run; the pairing state is now a typed record and the daemon module is back to zero mypy errors.
- `opendl doctor` now reports the real console-script location for the running interpreter (e.g. `<venv>/bin/opendl`) when `opendl` is installed but its directory is not on `PATH`, instead of always suggesting `~/.local/bin`.
- MCP tests no longer depend on the test runner's free disk space (the 256 MiB headroom is disabled in test servers and covered by a dedicated mocked policy test), so the suite passes on small tmpfs/CI volumes.
- Prior to publishing, README/quickstart/FAQ/MCP docs noted `opendl-cli` was not yet on PyPI *(superseded: `opendl-cli` and GitHub Releases are now live)*.
- Renamed the PyPI distribution to **`opendl-cli`** (the `opendl` name on PyPI belongs to an unrelated project); the console commands remain `opendl` and `opendl-mcp`.
- Separated download folders from state: `-o` / `--download-dir` now only selects where files are saved, while the SQLite DB, daemon token, and encryption key always live in the per-user state directory unless `--db` is given explicitly.
- `opendl web` now opens the dashboard in the default browser and signs in automatically via a single-use, 2-minute `#pair=` fragment (use `--no-open` or `OPENDL_NO_BROWSER=1` to disable). The dashboard also opens the sign-in dialog automatically on `401`.
- `opendl token` now reads/persists the daemon token in the state directory; `opendl token --new` rotates the token of a running daemon via `/api/token_rotate`.
- Auto-categorization is now off by default across Manager, CLI (`--categorize` / `--no-categorize`), TUI, and Web Dashboard.
- Windows daemon binds are exclusive (`allow_reuse_address = False` + `SO_EXCLUSIVEADDRUSE`), and bind failures raise an actionable `DaemonBindError` / exit message instead of a traceback.
- `POST /api/auth/pair` and `POST /api/auth/login` now enforce the same `X-OpenDL-CSRF: 1` + same-origin `Origin` check documented for session-mutating requests.
- `opendl web` now opens an already-running daemon dashboard for the same DB/port instead of failing with a port conflict error.
- Added a loopback-only `POST /api/open_folder` endpoint (never executes downloaded files) and an **Open Folder** button in the Web Dashboard Inspector.
- `opendl doctor` reports optional backends/extras (`aria2c`, `yt-dlp`, `qBittorrent`, `rich_tui`, `mcp`) and uninitialized DB/token as `info` instead of noisy warnings, checks `yt_dlp` as a Python module as well as `PATH`, verifies whether `opendl` is on `PATH` (`cli_path`), uses `importlib.util.find_spec`, and points to `opendl-cli[tui]` / `opendl-cli[mcp]` / `opendl-cli[ytdlp]`.
- Updated remaining `opendl[...]` install hints in `opendl/mcp/server.py`, `opendl/tui/modals.py`, and `opendl/tui/views.py` to `opendl-cli[...]`.
- Browser extension: split `manifest.chrome.json` / `manifest.firefox.json` (Chrome service worker vs Firefox background scripts), added `http://[::1]/*` host permission, persistent token storage in `storage.local` with migration from session storage, and Options **Test connection** now tests the values currently in the form.
- Added `scripts/build_extension.py` (validates manifests, stages and zips Chrome/Firefox packages) and `scripts/build_binaries.py` (PyInstaller one-file `opendl`/`opendl-mcp` portable zips with launchers/readme).
- Upgraded `scripts/install.ps1` (Python 3.10+ check, `pipx` preference, `-Full` / `-NoPathUpdate` switches, automatic User-scope `Scripts` PATH addition, post-install `doctor` check) and `scripts/install.sh` (fallback to `$BIN_DIR/opendl doctor`).
- Added `.github/workflows/release.yml` (with release-tag vs package-version verification, tests, wheel/sdist build and clean-venv check, portable binaries collecting `tzdata`, extension zips, PyPI Trusted Publishing, and a GitHub Release with `SHA256SUMS`). Added `macos-latest` to `.github/workflows/ci.yml`, set UTF-8 environment variables, fixed the Rich console test for legacy Windows code pages, deduplicated `MANIFEST.in`, updated `.gitignore`, and refreshed `uv.lock` for `opendl-cli`.
- Added `opendl doctor` first-run diagnostics, explicit `opendl update` release checking without silent self-update, opt-in local-only telemetry foundation (off by default, no upload), and privacy/security/quickstart/MCP/extension/FAQ/support documentation.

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
