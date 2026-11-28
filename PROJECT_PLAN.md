# OpenDL — پروژه‌ی واحد دانلود منیجر ترمینالی (طرح کامل)

> **هدف:** ترکیب بهترین ویژگی‌های ابزارهای تست‌شده (aria2، Surge، Ario، milmil7/dl، ytdlp-tui، ls-torrent-tui، rtorrent، yt-dlp) در **یک پروژه‌ی واحد**، **قابل اجرا** و **قابل تست**، با تست کامل روی **Google Colab** و تست نسخه‌ی نهایی روی سیستم محلی (ویندوز)، و **مخزن محلی (local git repo)**.
> نام پکیج: `opendl`. محل: `C:\Users\ASUS\Desktop\DanielEmpire`. مجوز پیشنهادی: MIT.

---

## ۰) خلاصه‌ی اجرایی (Executive Summary)

پروژه‌ی قبلی ما ۷ ابزار ترمینالی دانلود را در Colab **واقعاً دانلود و تست** کرد و نقشه‌ی ادغام داد. این پروژه **OpenDL** آن نقشه را پیاده می‌کند. برای تضمین **قابلیت اجرا و تست‌پذیری واقعی** در همین محیط (ویندوز محلی + Colab لینوکس)، هسته **Pure Python 3.12+ با کتابخانه‌ی استاندارد** است (بدون نیاز اجباری به Rust/aria2)، و **آداپتورهای اختیاری** به `aria2c`، `yt-dlp` و `qBittorrent` دارد.

### انتخاب فنی و دلیل (با دلیل، قابل چالش)
- **هسته Pure-Python (stdlib)**: چون هدف «تست همه‌چیز واقعی و اجرا روی Colab + ویندوز بدون نصب ابزارهای سنگین» است. چنداتصالی HTTP با `http.client` + `threading`، resume با `Range`، persistence با `sqlite3`، daemon با `http.server`، CLI با `argparse`. 
- **چرا نه Rust؟** در تحلیل قبلی پیشنهاد شد، اما در محیط فعلی محلی Rust نصب نیست و ساخت کامل موتور aria2 در Rust پرریسک/غیرقابل‌اثبات است. OpenDL معماری مشابه دارد اما **همین حالا اجرا می‌شود و تست می‌شود**. (مهاجرت هسته به Rust مسیر آینده در «خارج از دامنه».)
- **آداپتورهای اختیاری** (همان «موتور پایه + ادغام» که برنده بود): 
  - `aria2c` backend از طریق **JSON-RPC** (BitTorrent/Metalink/FTP/SFTP/web-seed + چنداتصالی پیشرفته) — اگر `aria2c` نصب باشد. 
  - `yt-dlp` backend برای ویدیو/صدا — اگر `yt-dlp` نصب باشد. 
  - پل `qBittorrent` Web API — اختیاری.
- **بدون هیچ وابستگی اجباری**؛ اگر `rich` نصب باشد TUI زیباتر، وگرنه TUI ساده. ما برای تست به `rich` وابسته نیستیم.

---

## ۱) اهداف و غیراهداف

### اهداف (In scope)
1. CLI کامل + daemon headless + TUI ساده + حالت `fetch` بدون daemon. 
2. چندپروتکل: HTTP/HTTPS هسته‌ای؛ FTP/SFTP/BitTorrent/Metalink از طریق backend aria2؛ ویدیو از طریق yt-dlp. 
3. چنداتصالی + resume + retries + speed-limit + checksum + integrity + اتمیک rename. 
4. صف نام‌دار + اولویت + concurrency + pause/resume/cancel + queue events. 
5. زمان‌بندی (schedule) یک‌بار/روزانه/هفتگی + start/stop window. 
6. persistence (SQLite) + resume پس از restart. 
7. event hooks (on success / on error / on queue empty) + اسکریپت. 
8. چیدمان خودکار فایل + categorization. 
9. JSON output schema نسخه‌بندی‌شده (`--output-version 1`). 
10. token auth برای daemon + remote. 
11. یادداشت/هندآف کامل + تست + امتیاز.

### غیراهداف (Out of scope / صادقانه)
- پیاده‌سازی کامل BitTorrent از صفر (به `aria2c`/`rtorrent`/qBit می‌سپاریم). 
- GUI گرافیکی. 
- موتور خالص Rust (مسیر آینده). 
- وب‌سرور عمومی اینترنتی. 
- تضمین «بی‌نقص مطلق»: ما **تست‌پذیر و قابل‌اثبات** می‌سازیم و امتیاز را صادقانه می‌دهیم.

---

## ۲) نگاشت ویژگی‌ها از ابزارهای تست‌شده (ادغام)

| ویژگی | منبع | چگونه در OpenDL | 
|---|---|---|
| چنداتصالی + split + k | aria2/Surge | `connections`, `min_split_size` |
| resume + control file | aria2/Surge/Ario/rtorrent | `*.opendl` + SQLite resume |
| speed limit | aria2/Surge/rtorrent | token-bucket `RateLimiter`, `surge limit`-مانند `set_limit` |
| JSON-RPC daemon + token | aria2/Surge | daemon `/api/*`, bearer token |
| CLI add/ls/pause/resume/rm/cancel/wait/fetch | Surge | `opendl add|get|ls|pause|resume|refresh|limit|rm|cancel|wait|fetch|server|config` |
| حالت headless + service | Surge/Ario | `server`, `service`(راهنما) |
| batch `--batch` + clipboard | Surge/Ario | `--batch`, `--confirm` |
| JSON schema نسخه‌بندی‌شده | Surge | `--output-version 1`, `cli-output` schema |
| صف نام‌دار + اولویت | Ario/Surge/qBit | `Queue`, `priority` |
| زمان‌بندی یک‌بار/روزانه/هفتگی + start/stop | Ario | `Schedule` + scheduler thread |
| event hooks (on success/on stop) | Ario | hooks + env vars |
| چیدمان خودکار + categories | Ario | `categorize` + `category_locations` |
| TUI کیبورد/ماوس/تم | Surge/Ario/rtorrent/milmil7 | `tui` (rich اگر باشد) + keybindings + concurrency نمایش |
| ویدیو/صدا | ytdlp-tui + yt-dlp | `yt-dlp` backend |
| BitTorrent/Metalink/FTP/SFTP | aria2/rtorrent/qBit | `aria2c` backend + web-seed + torrent |
| پل qBittorrent | ls-torrent-tui | `qbittorrent` adapter (اختیاری) |
| concurrency ساده | milmil7/dl | `max_concurrent` (پیش‌فرض 3 در ساده، 4 هسته‌ای) |
| remote SSH/tunnel | Ario | daemon remote + token (راهنما) |
| `fetch` بدون daemon | Surge | `opendl fetch` |
| Colab `dl run` پیشنهادی | (جدید) | `scripts/colab_test.py` + `opendl.colab` helper |

---

## ۳) معماری

```
opendl/
  __init__.py            # نسخه
  __main__.py            # python -m opendl
  model.py               # Job, Status, Queue, Profile, Schedule, Event, Checksum
  ratelimit.py           # RateLimiter (token bucket)
  store.py               # SQLite persistence (jobs, queues, schedules, events)
  probe.py               # probe URL (size, ranges, filename, etag, content-type)
  engine/
    __init__.py
    base.py              # Engine protocol
    http.py              # pure-python multi-segment HTTP(S) + resume + limit + retry + checksum
    aria2.py             # aria2c JSON-RPC backend (optional)
    ytdlp.py             # yt-dlp backend (optional)
    qbittorrent.py       # qBittorrent Web API adapter (optional)
  core.py                # DownloadManager: queue, concurrency, pause/resume/cancel, events, categorize, hooks
  scheduler.py           # scheduling
  hooks.py               # event hooks
  categorize.py          # file-type categorization
  daemon.py              # HTTP JSON API + token (stdlib)
  cli.py                 # argparse CLI
  tui.py                 # TUI (rich optional / plain fallback)
  colab.py               # helper برای اجرا در Colab
```

---

## ۴) مدل داده

**Job**: `id`, `url`, `filename`, `dest`, `status` (queued/active/paused/completed/failed/canceled), `priority`, `queue`, `protocol`, `backend`, `total`, `downloaded`, `speed`, `connections`, `checksum`+`checksum_type`, `retries`, `speed_limit`, `created`, `started`, `finished`, `error`, `segments`, `resume_token`, `category`, `schedule_id`, `meta`.
**Queue**: `name`, `concurrency`, `priority`, `speed_limit`, `default_dir`, `events`.
**Schedule**: `id`, `job`/`queue`, `type` (at/daily/weekly/interval), `at`, `tz`, `start`/`stop`, `days`, `enabled`.
**Event**: `type`, `job_id`, `queue`, `time`, `data`.
Persistence در SQLite (`opendl.db`).

---

## ۵) CLI (سطح کاربردی)

`opendl add|get URL...`, `--output`, `--batch`, `--confirm`, `--output-version 1`, `--queue`, `--priority`, `--connections`, `--max-download-limit`, `--checksum`, `--checksum-type`, `--backend auto|http|aria2|ytdlp`, `--category`, `ls [--json]`, `pause`, `resume`, `refresh`, `limit`, `rm [--purge]`, `cancel`, `wait`, `fetch`, `server [--port --token]`, `server start|status|stop`, `connect`, `config`, `token`, `schedule add|ls|rm`, `queue ...`, `service`, `hooks ...`, `version`.

---

## ۶) Daemon HTTP API (token)

`GET /api/ls`, `POST /api/add`, `POST /api/pause`, `POST /api/resume`, `POST /api/rm`, `POST /api/cancel`, `POST /api/limit`, `GET /api/status`, `POST /api/schedule`, `GET /api/version`. Bearer token. JSON. همان اسپیریت Surge + aria2 RPC.

---

## ۷) امنیت

- token برای daemon (ذخیره در فایل محلی، مجوز کاربر، نه در گیت). 
- هیچ رمز/کلیدی در کد/لاگ/گیت. 
- اعتبارسنجی مسیر (جلوگیری از path traversal روی نام فایل). 
- `--insecure-*` فقط صریح. 
- هوک‌ها با متغیر محیطی، بدون ورودی تعاملی. 
- فایل‌های موقت اتمیک + `.opendl`. 

---

## ۸) استراتژی تست (همه در Colab، فقط نهایی محلی)

- **Unit**: probe، segmentation، resume، rate limit، checksum، categorize، schedule، store، JSON schema. 
- **Integration**: سرور HTTP محلی Range-capable + فایل تصادفی + sha256؛ multi vs single؛ resume؛ speed-limit؛ retries؛ queue concurrency؛ persistence/restart؛ daemon API + token؛ hooks. 
- **اینترنت**: یک دانلود HTTPS واقعی. 
- **Colab**: `scripts/colab_test.py` روی VM تازه (`colab run`)؛ نصب + `python -m unittest`. 
- **محلی فقط نسخه‌ی نهایی**: `python -m unittest` + اجرای CLI روی ویندوز. 
- **تست TUI**: smoke بدون TTY (fallback) + اگر rich باشد.
- **Nothing half-done**: هیچ ویژگی‌ای بدون تست موفق در لیست «done» نمی‌آید؛ موارد تست‌نشده در `HANDOFF.md` صریح می‌مانند.

---

## ۹) معیار امتیازدهی (Scoring Rubric) → هدف > 9

امتیاز ۰..۱۰، میانگین وزنی محورها، **فقط با شواهد** (تست موفق/فایل واقعی). هیچ موردی بدون اثبات امتیاز نمی‌گیرد.

| محور | وزن | چه باید اثبات شود |
|---|---|---|
| درستی کارکرد (correctness) | 3 | دانلود + sha256 + resume + size + checksum روی فایل واقعی |
| کامل‌بودن ویژگی (coverage) | 2 | CLI + daemon + TUI + queues + schedule + hooks + categories + backends |
| قابلیت تست + تکرارپذیری | 1.5 | unit+integration، Colab، محلی، بدون فلاکی |
| پایداری/مدیریت خطا | 1 | retries، pause/resume، restart-resume، خطاهای شفاف |
| چندپروتکل/ادغام | 1 | HTTP + aria2 backend + yt-dlp + torrent مسیر |
| امنیت/حریم خصوصی | 0.5 | token، هیچ secret در گیت، path-safe، local-only |
| کیفیت کد/مستندات/هندآف | 1 | README + PLAN + HANDOFF + schema + lint-clean |

**قانون کاربر**: اگر امتیاز < 9 → **تکرار فرایند** (رفع کمبود + تست دوباره) تا ≥ 9. اما اگر بعد از تکرار صادقانه هم <9 بود، **دلیل دقیق** می‌نویسم؛ عدد را دروغ نمی‌گویم.

---

## ۱۰) فازهای اجرا

- **P0**: پوشه + طرح + handoff. 
- **P1**: هسته (model/ratelimit/http/probe/store/categorize). 
- **P2**: DownloadManager + scheduler + hooks. 
- **P3**: CLI + JSON schema. 
- **P4**: daemon + token. 
- **P5**: TUI. 
- **P6**: backends (aria2/ytdlp/qbittorrent). 
- **P7**: تست‌ها (unit+integration). 
- **P8**: Colab test. 
- **P9**: local git repo + امنیت. 
- **P10**: نسخه‌ی نهایی + تست محلی + امتیاز + گزارش + handoff نهایی.

---

## ۱۱) تحویل‌پذیرها (Deliverables)

`PROJECT_PLAN.md`, `HANDOFF.md`, `README.md`, `pyproject.toml`, پکیج `opendl`, `tests`, `scripts/colab_test.py`, **local git repo** (بدون secret), گزارش تست + **امتیاز نهایی از ۱۰**.

---

## ۱۲) ریسک‌ها و کاهش آن

- Colab ناپایدار → `colab run` یک‌شات + retry + `colab stop`. 
- TUI بدون TTY → fallback ساده + smoke. 
- سرور بدون Range → fallback single-stream. 
- ویندوز path → `pathlib`, جلوگیری از traversal. 
- وابستگی → stdlib هسته، extras اختیاری. 
- «کاملاً بی‌نقص» → معیار قابل‌اثبات + تکرار + امتیاز صادقانه.



---

## UPDATE (final)
**Implemented + tested (110 tests; post-audit 2026-11-27):** MCP (FastMCP 21 tools + resources + prompts + stdio + streamable-http + `TokenVerifier` + SSRF/scheme/path safety); **SSRF-via-redirect hardening**; mirrors/failover + fastest-mirror; checksum sha256/sha1/md5/sha512 + manifest **helper APIs**; **GPG/cosign helpers** (not auto-wired); **ffmpeg/yt-dlp helpers** (post-process extract/move/rename/hook is wired); **watch-folder/RSS/profiles helpers** (no CLI watcher); **notifications/webhook** (wired); **metrics**; `opendl log`; **attractive rich TUI** + `/` search; **web dashboard** + `/metrics`; **P1-P8** (`opendl/extra2.py`): per-domain rate + auth (wired), proxy/TLS (helper only), bandwidth scheduling + quota (helper only), BitTorrent passthrough + seeding (wired via `--aria2-arg`/meta), `service --install` + `connect --start-tunnel`.
**Bare `opendl` opens TUI.** `opendl tui`. `opendl web`. `opendl server`. `opendl mcp`. `opendl-mcp`. 
**`service` + `connect`** now implemented. **Still out-of-scope:** P9 Rust, P10 from-scratch BitTorrent. `DanielEmpire` pre-existed; project in `OpenDL`. **`FEATURES_PLAN.md`.** **local git; user pushes to GitHub; no secrets.** CI `.github/workflows/ci.yml`.
