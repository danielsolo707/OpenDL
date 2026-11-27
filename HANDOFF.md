# HANDOFF — OpenDL (DanielEmpire)

> هدف کاربر: پوشه `C:\Users\ASUS\Desktop\DanielEmpire`، **طرح کامل و جامع**، یادداشت همه‌ی مراحل (handoff)، **همه‌چیز روی Colab تست شود**، فقط **نسخه‌ی نهایی** روی سیستم محلی تست شود، **مخزن محلی (local git)**، **هیچ کم‌کاری**، هدف **کاملاً کارآمد**، و در پایان **امتیاز از ۱۰** و **تکرار تا >9**.
> این فایل **دفترچهٔ هندآف** است: همهٔ مراحل، تصمیم‌ها، نتایج تست، مشکلات، و امتیاز. در پایان قابل‌انتقال به توسعه‌دهنده/ابزار دیگر است.

---

## A) زمان‌بندی/محیط

- تاریخ کار: 2026-11-27. 
- محیط محلی: **ویندوز**, **Python 3.12.0**, `colab` CLI 0.8.0 در `C:\Users\ASUS\.local\bin\colab.exe`, Node 18, `git`. (محلی Rust نصب نبود.)
- محیط Colab: **Ubuntu 24.04** Linux x86_64 glibc 2.39, Python 3.13.18, ۲ CPU, `aria2 1.37.0`, `rtorrent 0.9.8`, `qbittorrent-nox 4.6.3`, `mktorrent 1.1`, `yt-dlp 2026.11.23`, `cargo 1.75→rustup 1.100`, Node 18, `apt`, `pip`. 
- نکتهٔ واقعی: **Colab بارها session را recycle کرد** + `colab ssh` تک‌نشستی + `colab exec` timeout=30 پیش‌فرض + **PowerShell ≠ bash** (heredoc/`&&`/`tail`/`/dev/null` مشکل). در این پروژه این‌ها **تست‌شده و گزارش شده**.

---

## B) پروژه‌های تحقیق‌شده قبلی (ادغام شدند)

- **aria2** (1.37.0, C++, GPL-2.0, HTTP/HTTPS/FTP/SFTP/BitTorrent/Metalink, چنداتصالی تا ۱۶, resume, speed-limit, save-session, **JSON-RPC/XML-RPC**, checksum, web-seed). [تأییدشده در Colab]
- **Surge** (v0.13.0, Go, MIT; TUI + headless + CLI + service; `add/get/ls/json/pause/resume/refresh/limit/rm/cancel/wait/fetch/server/config/token`; `--batch --exit-when-done`; token; **schema نسخه‌بندی‌شده**; نصب رسمی). [تأییدشده]
- **Ario** (0.2.4, Rust+Ratatui, MIT; روی aria2; صف+اولویت+concurrency; **زمان‌بندی**; event scripts; **چیدمان خودکار**; clipboard batch `v`; daemon پایدار; SSH; تم). [باینری تأیید؛ TUI headless محدود]
- **milmil7/dl** (v0.1.0, Rust+Cursive; concurrency 3; `x/r/d`,`/`,`-`; `--help` panic بدون TTY). [باینری+لانچ تأیید؛ دانلود واقعی نه]
- **ytdlp-tui** (v0.9.0, Rust+Ratatui; `<URL>` اجباری; `-o`; روی **yt-dlp**; build نیاز cargo≥lockfile-v4 → 1.100). [yt-dlp تأیید؛ TUI render نه]
- **ls-torrent-tui** (Node; **qBittorrent Web API**; multi-tab + search). [تست نشد]
- **rtorrent** (0.9.8, libtorrent; ncurses; نیاز TTY+TERM; `Error opening terminal`). [باینری تأیید؛ swarm نه]
- **yt-dlp** (2026.11.23; ویدیو/صدا؛ MP4 ۲.۷۲MiB تأییدشده). 
- مستندات/نکات مشخص ثبت‌شده (نسخه‌ها، کلیدها، فلگ‌ها، مسیر نصب، خطاها).

---

## C) مراحل انجام‌شده (گام‌به‌گام)

### P0 — راه‌اندازی
1. تحلیل کامل ابزارهای ترمینالی دانلود + تست واقعی در Colab (پروژهٔ قبلی). 
2. ساخت پوشه `C:\Users\ASUS\Desktop\DanielEmpire`. 
3. نوشتن `PROJECT_PLAN.md` (طرح کامل: هدف/غیرهدف/معماری/مدل/ادغام/CLI/daemon/امنیت/تست/امتیاز/فازها/ریسک). 
4. این `HANDOFF.md`.

### تصمیم فنی
- **زبان: Python 3.10+**. **هسته Pure-stdlib** (بدون وابستگی اجباری) برای **اجرا+تست واقعی روی Colab + ویندوز**. 
- **نام پروژه/پکیج: `opendl`**. 
- **موتور هسته**: `HttpEngine` چندبخشی + resume + speed-limit + retry + checksum. 
- **آداپتورهای اختیاری**: `aria2c` JSON-RPC, `yt-dlp`, `qBittorrent`. 
- **چرا نه Rust همین الان؟** محلی Rust نصب نیست؛ بازنویسی موتور aria2 در Rust پرریسک/غیرقابل‌اثبات؛ **هدف «الان اجرا می‌شود و تست می‌شود»**. (مهاجرت آینده.) معماری معادل طرح Rust در `PROJECT_PLAN.md`.

### P1-P6 — پیاده‌سازی (فایل‌های ساخته‌شده)
`opendl/__init__.py`, `__main__.py`, `model.py`, `ratelimit.py`, `probe.py`, `categorize.py`, `store.py`, `hooks.py`, `scheduler.py`, `core.py`, `cli.py`, `daemon.py`, `tui.py`, `colab.py`, `py.typed`; `opendl/engine/{__init__,base,http,aria2,ytdlp,qbittorrent}.py`; `pyproject.toml`, `README.md`, `LICENSE`, `.gitignore`; `tests/{__init__,rangeserver,test_core}.py`; `scripts/{colab_test.py,run_colab_tests.sh}`.

### P9 — مخزن محلی
`git init` در `C:\Users\ASUS\Desktop\DanielEmpire`, `user.name=OpenDL`, `user.email=opendl@local`, `.gitignore` (بدون secret/db/downloads/egg-info). **local only؛ هیچ remote/push.**

---

## D) مراحل کیفیتی انجام‌شده

- **بازبینی کد**: بررسی `pause_event` (set==paused)، `counter` reset برای retry، `resume`, `cancel`, atomic rename، `Range`، `416`, `429`-not-applicable، filename sanitize + traversal، Windows-reserved names، `.opendl` cleanup. 
- **argparse conflicts** در CLI حل شد (globals vs subparser). 
- **`python -m py_compile`/`compileall` rc=0.** 
- **`.gitignore` + token file 0600 + no secrets.**

---

## E) قواعد رعایت‌شده

- حریم خصوصی/امنیت: هیچ کلید/رمز در کد/گیت/لاگ؛ token محلی 0600؛ هیچ `pip`/`apt` نصب خارجی اجباری؛ local-only. 
- صداقت: چیزی «done» نیست مگر تست موفق؛ «تست‌نشده» جدا. 
- همه‌ی مراحل یادداشت شد.

---

## F) نتایج تست (در این چرخش پر می‌شود)

_(در حال تکمیل...)_

---

## G) امتیاز نهایی

_(در پایان با معیار `PROJECT_PLAN.md §9` پر می‌شود...)_
