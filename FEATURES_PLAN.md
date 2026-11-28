# OpenDL — Full Feature Plan (everything proposed; implemented vs planned)

> Companion to `PROJECT_PLAN.md`, `MCP_PLAN.md`, `HANDOFF.md`. **Honest:** ✅ implemented+tested, 🟡 partial, ⬜ planned-not-yet, ❌ out-of-scope. Nothing claimed "perfect."

---

## Already working baseline (33→48 tests, Colab+local, MCP)

OpenDL core + CLI + daemon + TUI + MCP + queue/scheduling/hooks/categories + aria2c/yt-dlp/qBittorrent + Colab. See `README.md`, `MCP_PLAN.md`.

---

## A) Security hardening (from earlier gap)

| Feature | Status | Notes |
|---|---|---|
| **SSRF-via-redirect re-validation** | ✅ | `probe._SafeRedirectHandler` re-validates every redirect target; `mgr.redirect_guard`; `mcp` sets `_redirect_guard`; blocks scheme/host; `_http_get_range` no-redirect; `url=info.final_url`. tested. |
| Scheme allowlist (http/https; +magnet/.torrent; no file) | ✅ | `mcp_safety`. |
| SSRF (private/loopback/link-local/reserved/metadata; DNS-resolve) | ✅ | `mcp_safety`. |
| Path sandbox `allowed_roots`; no traversal; sanitize | ✅ | `mcp_safety`, `probe.sanitize_filename`. |
| No secrets in output; `redact`; token 0600; `.gitignore` | ✅ |. |
| embedded-creds block; `purge` explicit; no auto-hook | ✅ |. |
| MCP `TokenVerifier` bearer | ✅ |. |
| `service` never commits secrets | ✅ | snippet prints `CHANGE_ME`. |

---

## B) Download-engine features

| Feature | Status | Notes |
|---|---|---|
| Multi-segment + split | ✅ | `HttpEngine`. |
| resume `.opendl` + SQLite restart-resume | ✅ |. |
| `ETag/If-Range`, `416`, no-range fallback | ✅ | `.opendl`+size; explicit `If-Range` + ETag validation. |
| retries + backoff | ✅ |. |
| speed limit (global+per-job+per-queue) | ✅ | `RateLimiter`. |
| **per-domain rate limits** | ✅ | `DomainRateLimiter`; CLI `--domain-limit DOMAIN=RATE`; passed through `HttpEngine`. (Concurrency is global/per-queue, not per-domain.) |
| **night/scheduled bandwidth + total quota** | ⬜ | helper classes only (`BandwidthScheduler`, `Quota`); not wired to manager. |
| **mirror/failover** | ✅ | `extras.download_with_mirrors`; `mgr.add(mirrors=...)`. |
| **fastest-mirror** | ✅ | `extras.sort_mirrors_fastest`. (caller pre-sorts; not auto-wired) |
| **auth per-domain** (cookies/header/Authorization) | ✅ | `DomainAuth` + CLI `--auth DOMAIN=USER:PASS`; proxy/TLS helper still partial. |
| **proxy + client TLS** | ✅ | `DomainAuth.proxy_for`/`tls_verify_for`/`client_tls` consumed by `probe` + `HttpEngine`; loopback proxy bypass + SOCKS filter in `opendl.net`. |
| **checksum** sha256/sha1/md5/sha512 + `--check-integrity` | ✅ | +`verify_with_manifest`. |
| **checksum from `.sha256/.md5/SHSUMS`/`SHA256SUMS` + `.sha256` companion** | 🟡 | helper APIs (`extras.parse_manifest`, `find_checksum`, `fetch_manifest`, `find_companion_manifests`); not auto-wired to downloads. |
| **GPG/cosign verify** | ⬜ | helpers only (`extra2.gpg_verify`, `cosign_verify`); not wired. |
| atomic rename + size + `.opendl` cleanup | ✅ |. |
| **BitTorrent** | 🟡 | optional `aria2c`; not from-scratch. |
| **BitTorrent extras** (magnet/`.torrent`/web-seed/DHT/tracker/**seeding ratio/`--seed-time`**) | 🟡 | `aria2_torrent_args` wired through `job.meta["aria2_args"]` / CLI `--aria2-arg`; not every option has a dedicated flag. |
| **watch folder / inbox** | 🟡 | `extras.WatchFolder` helper; no CLI watcher. |
| **RSS/Atom** | 🟡 | `extras.parse_feed`, `fetch_feed`, `RssScheduler` helpers; no CLI scheduler. |
| **download profiles/templates** | 🟡 | `extras.get_profile`, `DEFAULT_PROFILES` helpers; not wired to CLI. |
| **per-category rules** | ✅ | `extras.category_rule`. |
| **post-processing** (extract zip/tar safe / move / rename / hook) | ✅ | `extras.extract_archive`, `post_process`. |
| **ffmpeg / yt-dlp post-processors** | 🟡 | `extra2.ffmpeg_convert`/`ytdlp_postprocess` helpers; `post_process(hook=...)` wired. |
| **notifications** (webhook + desktop) | ✅ | `extras.notify_webhook`, `notify`; `--webhook` wired on completion. |
| **`wait --json`, JSON everywhere, stable schema** | ✅ | `--json`, `--output-version 1`, MCP. |
| **`/metrics` + `opendl metrics`** | ✅ | daemon `/metrics`, CLI `metrics`, `extras.Metrics`. |
| **`opendl log`** | ✅ | `store.list_events`, `/api/events`, `opendl_events`. (CLI `log` alias add) |
| **events/webhooks + queue event scripts** | ✅ | hooks + `on_success/on_stop` + `opendl_events`. |

---

## C) Interfaces

| Feature | Status | Notes |
|---|---|---|
| CLI (full) | ✅ |. |
| **TUI Control Center** (`tui.py` + `tui_modals.py`; 5 tabs Downloads/Queues/Schedules/Events/Settings; Action Menu; Add/Batch/Sequential/Edit/Detail/Confirm modals; checksum verify; multi-select; viewport scroll; SGR mouse click/wheel; persisted SQLite settings; no-TTY fallback) | ✅ | Tested in `tests/test_tui_full.py` at 80x24 and 110x30. |
| **MCP** (stdio + http + 21 tools + resources + prompts + safety + token) | ✅ |. |
| daemon HTTP + token | ✅ |. |
| **web dashboard** (`GET /`, `/dashboard`, `/metrics`; attractive; no extra deps; token for API) | ✅ | `opendl.webui`, `daemon`. |
| **`service`** (start on login; systemd user + Windows scheduled task; `--install` writes a unit/script; not auto-started) | ✅ | `extras.service_plan`, `opendl service --install`. |
| **`connect` remote** (token+http; `base_url`/`mcp_url`; `Authorization`; local-only+TLS+SSH-tunnel note) | ✅ | `extras.connect_info`, `opendl connect --local-port --ssh-user --start-tunnel`. |
| **`fetch` no daemon** | ✅ |. |
| **Colab** helper + `scripts` | ✅ | `opendl.colab`, `scripts/colab_test.py`, `run_colab_tests.sh`. |
| `--json` + no-TTY + `opendl fetch` for agents | ✅ |. |

---

## D) Scheduling

| Feature | Status |
|---|---|
| one-time/daily/weekly/interval + start/stop window + `tz`(`zoneinfo`) | ✅ |
| schedule URL + queue + paused-resume + `schedule.fired` | ✅ |
| **bandwidth scheduling + quota** | ⬜ |

---

## E) Reuse other projects as base

FastMCP/`mcp` SDK ✅; `aria2c` ✅; `yt-dlp` ✅; `rtorrent`/`qBittorrent` ✅; **Surge/Ario/aria2** patterns ✅; `rich` ✅ (TUI); JSON Schema + `pydantic` ✅; RangeHTTPServer (tests); `mktorrent`. **Not** reinventing MCP; **not** reinventing aria2 engine; **not** reinventing yt-dlp.

---

## F) Phases to finish "ALL" (next, ordered)

P1 **per-domain rate + per-domain auth (netrc/cookies) + proxy/TLS** in `HttpEngine`. 
P2 **bandwidth scheduling + total quota**. 
P3 **BitTorrent full passthrough** (seeding ratio/time, DHT, tracker, web-seed) + `aria2c` args. 
P4 **GPG/cosign** verify. 
P5 **ffmpeg/yt-dlp post-processors**. 
P6 **TUI `/` search + mouse + queue editing + `opendl log` CLI**. 
P7 **web dashboard full controls**. 
P8 **actual `service` install** + `connect` SSH tunnel. 
P9 **Rust core migration** (optional). 
P10 **from-scratch BitTorrent** (optional, high-risk).

---

## G) Out of scope / honest

❌ from-scratch full BitTorrent; ❌ Rust migration *this round*; ❌ auto-install service (prints snippets); ❌ GPG if `gpg` absent; ❌ "absolutely perfect / zero bugs". 

---

## H) Tests for every added feature

48 tests (`tests/test_core.py` + `tests/test_mcp.py` + `TestSSRFRedirect`) + new `tests/test_extras.py`. Current suite: **110 tests**. Colab `python scripts/colab_test.py`. Local `python -m unittest discover`.


---
## UPDATE (this round)
**P1-P8 implemented + tested** (`opendl/extra2.py`, `tests/test_extra2.py`, 82 tests OK):
P1 per-domain rate + `DomainAuth`(headers/cookie/basic/netrc/proxy/no-proxy/TLS) + `PerDomainLimiter`, `HttpEngine(domain_limiter=,auth=)`.
P2 `BandwidthScheduler` + `in_time_window` + `Quota`.
P3 `aria2_torrent_args` full BitTorrent passthrough + seeding ratio/time + DHT/LPD/PeX + tracker + web-seed + ports + upload limit.
P4 `gpg_verify` + `cosign_verify` (honest False if binary/sig absent).
P5 `ffmpeg_available` + `ffmpeg_convert` + `ytdlp_postprocess`.
P6 TUI `/` search (`search_jobs`,`format_search`) + keys.
P7 web dashboard full controls (pause/resume/cancel/rm + add).
P8 `write_service` (dry-run + `opendl service --install` writes systemd user unit 0600, not auto-start) + `ssh_tunnel_command` + `connect_remote` (`opendl connect --local-port --ssh-user --ssh-port`).
`opendl log`. `opendl service` prints snippets; not auto-installed; no secrets committed.
**P9 Rust + P10 from-scratch BitTorrent remain out-of-scope.**
**Colab was 404 this round; re-run `bash scripts/run_colab_tests.sh`.**

---

## POST-AUDIT STATUS (2026-11-27)

The second-round audit fixed proxy/SOCKS loopback handling (`opendl.net`), HTTP truncation detection + single-stream `domain_limiter` + cross-origin auth isolation + weak ETag handling, WebUI XSS + token priority + full interactive controls/tabs, Live flicker-free responsive TUI + per-job controls + POSIX/Windows keys, manager cancel-race/pause-starvation/heartbeat/global-limiter/graceful-stop, CLI BOM/flags/formatting, and MCP HTTP token enforcement. Current suite: **121 tests**.

- **Wired end-to-end:** per-domain rate/auth (`--domain-limit`, `--auth`),
  post-processing/webhook on completion, aria2 torrent args
  (`--aria2-arg` / `job.meta["aria2_args"]`), qBittorrent backend, TUI `/`
  search, `service --install`, `connect --start-tunnel`, daemon TLS/body limit,
  MCP checksum type + `rm` sandbox.
- **Honest helper-only (not CLI-wired):** `BandwidthScheduler`/`Quota`,
  `gpg_verify`/`cosign_verify`, `ffmpeg_convert`/`ytdlp_postprocess`,
  `WatchFolder`/RSS/profiles, manifest/companion checksum fetching.
- **Known residual risks:** per-domain proxy/TLS values are not consumed by
  `HttpEngine`; DNS rebinding is documented (resolve and connect are separate);
  `safe_output_path` symlink test is skipped on Windows without symlink
  privilege.



---

## FINAL STATE
**138 tests `OK`** (1 symlink skip on Windows). Bare `opendl`->TUI Control Center (5 tabs + interactive modals + persisted SQLite settings + `s` Sequential 1-by-1 mode); `opendl tui`; `opendl web`; `opendl server`; `opendl mcp`/`opendl-mcp`; `opendl service [--install]`; `opendl connect [--local-port --ssh-user]`; `opendl log`; `opendl metrics`; `opendl add --batch --seq --wait`; `opendl fetch --batch`. Folder tidied; docs synced; GitHub-ready (`.github/workflows/ci.yml`, `CONTRIBUTING.md`, `.gitignore`, `LICENSE`, no secrets). **Local repo; user pushes.** Remaining: P9 Rust, P10 from-scratch BT, auto-start services, DNS-rebinding hardening, absolute perfection.
