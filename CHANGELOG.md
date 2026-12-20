# Changelog

All notable changes to OpenDL are documented in this file.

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
- README/quickstart/FAQ/MCP docs now say plainly that `opendl-cli` is not on PyPI and no GitHub Release exists yet, with source install as the working path and PyPI/portable builds marked as coming soon.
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
