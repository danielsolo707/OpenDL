# OpenDL — گزارش باگ‌ها و برنامهٔ اصلاح

> تاریخ بررسی: 2026-11-27  
> محدوده: کل مخزن `OpenDL` (کد، CLI، daemon، MCP، TUI، WebUI، موتورها، تست‌ها، مستندات)  
> وضعیت: اصلاح شد — `python -m unittest discover` = **136 تست** (۱ skip فقط برای symlink در Windows).

## راهنمای اولویت

- **P0 — بحرانی:** مسیر اصلی خراب/داده خراب/امنیت جدی. باید اول fix شود.
- **P1 — مهم:** رفتار نادرست یا قابلیت مستندشده که کار نمی‌کند.
- **P2 — متوسط/کم:** کیفیت، سازگاری، پیام خطا، تست‌ها و مستندات.
- **W — وصل‌نشده:** helper وجود دارد ولی در مسیر واقعی دانلود/CLI استفاده نمی‌شود.

---

## P0 — بحرانی

- [x] **P0-1. TypeError در بک‌اندهای aria2/yt-dlp**
  - محل: `opendl/core.py:332`، `opendl/engine/aria2.py:42`، `opendl/engine/ytdlp.py:17`
  - مشکل: `_run_job` همیشه `redirect_guard` را پاس می‌دهد؛ این دو موتور آن را در امضا ندارند.
  - اثر: هر job با `--backend aria2` یا `--backend ytdlp` از CLI/MCP/daemon fail می‌شود. تست‌ها موتورها را مستقیم صدا می‌زنند و این را نمی‌بینند.
  - راه‌حل: افزودن پارامترهای مشترک به امضای موتورها + تست integration از `DownloadManager`.

- [x] **P0-2. خرابی بی‌صدای resume در HTTP**
  - محل: `opendl/engine/http.py:64-106`، `:276-294`
  - مشکل الف: در retry، `_http_get_range` از `start` اولیه دوباره درخواست می‌کند و به همان فایل `ab` اضافه می‌کند؛ بایت‌ها تکرار می‌شوند.
  - مشکل ب: `Content-Range` اعتبارسنجی نمی‌شود؛ سرور می‌تواند ۲۰۶ از offset اشتباه بدهد و فایل خراب با size درست ذخیره شود.
  - اثر: فایل خراب با گزارش موفقیت؛ اگر checksum نباشد کاملاً بی‌صدا.
  - راه‌حل: track بایت‌های نوشته‌شده + truncate در retry، اعتبارسنجی `Content-Range`، رد ۲۰۰ برای Range، استفاده از `If-Range`/ETag.

- [x] **P0-3. برخورد نام فایل‌های یکسان**
  - محل: `opendl/core.py:158`
  - مشکل: `dest` بدون uniquification ساخته می‌شود.
  - اثر: دو job با نام یکسان روی یک `.part`/فایل نهایی می‌نویسند؛ خرابی یا overwrite.
  - راه‌حل: نام یکتا (`file (1).bin` یا hash) قبل از ساخت job.

- [x] **P0-4. نادیده گرفتن مسیر برگشتی engine**
  - محل: `opendl/core.py:338-348`
  - مشکل: `engine.download()` return می‌شود ولی استفاده نمی‌شود؛ yt-dlp ممکن است `.webm` بسازد و job `.mp4` بماند.
  - اثر: job با status COMPLETED ولی فایل ناموجود؛ `fetch` مسیر ناموجود چاپ می‌کند.
  - راه‌حل: گرفتن return، به‌روزرسانی `dest`/`filename`، بررسی وجود فایل قبل از COMPLETED.

- [x] **P0-5. دانلود تکراری در چند پروسه روی یک DB**
  - محل: `opendl/store.py:110-116`، `opendl/core.py:193-207`، `:246-266`
  - مشکل: `recover_unfinished` هر job فعال را در start به QUEUED برمی‌گرداند؛ `_dispatch` هم claim اتمیک ندارد.
  - اثر: دو پروسه (TUI/web/CLI wait) یک job را هم‌زمان دانلود می‌کنند.
  - راه‌حل: ستون‌های owner/heartbeat، claim اتمیک، recover فقط jobهای مرده.

- [x] **P0-6. race بین `fetch` و dispatcher**
  - محل: `opendl/core.py:493-506`
  - مشکل: `fetch` بعد از `add` مستقیماً `_run_job` را صدا می‌زند؛ dispatcher هم job QUEUED را برمی‌دارد.
  - اثر: دو بار اجرای engine روی یک job (مخصوصاً MCP `opendl_fetch`).
  - راه‌حل: claim اتمیک؛ اگر dispatcher برنده شد، `fetch` منتظر همان job بماند.

- [x] **P0-7. pause/resume نادرست + overwrite شدن PAUSED**
  - محل: `opendl/core.py:396-420`، `:308-320`، `opendl/cli.py:180`
  - مشکل الف: pause/resume وضعیت را اعتبارسنجی نمی‌کنند؛ `pause` بدون ID jobهای COMPLETED را هم PAUSED می‌کند و `resume` آن‌ها را دوباره QUEUED می‌کند.
  - مشکل ب: progress callback با job قدیمی (status=ACTIVE) کل رکورد را upsert می‌کند و PAUSED را overwrite می‌کند.
  - اثر: دانلود دوبارهٔ فایل‌های completed؛ pause نمی‌ماند.
  - راه‌حل: اعتبارسنجی وضعیت، فیلتر pause-all، و update فقط فیلدهای progress.

- [x] **P0-8. فرار symlink/hardlink در استخراج tar**
  - محل: `opendl/extras.py:129-144`
  - مشکل: فقط نام member چک می‌شود؛ `linkname` بررسی نمی‌شود.
  - اثر: hardlink به فایل بیرون از `dest` و overwrite آن؛ symlink در Linux و نوشتن memberهای بعدی بیرون از `dest`.
  - راه‌حل: `filter="data"` در Python 3.12+، رد/اعتبارسنجی symlink و hardlink.

- [x] **P0-9. MCP روی HTTP بدون token سرو می‌کند**
  - محل: `opendl/mcp_server.py:391-393`
  - مشکل: فقط warning می‌دهد و روی `0.0.0.0` بدون احراز هویت بالا می‌آید.
  - اثر: هر کسی می‌تواند add/fetch/rm کند.
  - راه‌حل: الزام token برای HTTP، یا refusal برای non-loopback بدون token.

- [x] **P0-10. daemon بدون TLS + توکن در query string**
  - محل: `opendl/daemon.py:45-50`، `:65-71`، `README.md:46,74,99`
  - مشکل: daemon فقط HTTP است ولی docs می‌گویند TLS؛ token با substring در query پذیرفته و چاپ می‌شود.
  - اثر: token/داده cleartext در شبکه؛ نشت token در history/log.
  - راه‌حل: TLS اختیاری با cert/key یا اصلاح docs؛ parse دقیق query + compare_digest؛ چاپ نکردن token روی non-loopback.

---

## P1 — مهم

- [x] **P1-11. پذیرش 200 برای Range در multi-segment**
  - محل: `opendl/engine/http.py:77`
  - اثر: کل body در یک segment نوشته می‌شود؛ size mismatch/fail.

- [x] **P1-12. clamp مرده برای segment بزرگ‌تر**
  - محل: `opendl/engine/http.py:185-192`
  - اثر: segment oversized هرگز truncate نمی‌شود؛ دانلود برای همیشه fail و `.opendl-parts` باقی می‌ماند.

- [x] **P1-13. size اشتباه برای `Content-Range: bytes 0-0/*`**
  - محل: `opendl/probe.py:96-107`
  - اثر: `probe().size == 1` و دانلود با size mismatch fail می‌شود.

- [x] **P1-14. نادیده گرفتن checksum_type در MCP**
  - محل: `opendl/mcp_server.py:148-151`
  - اثر: md5/sha1/sha512 معتبر → `checksum_verified: false`.

- [x] **P1-15. نادیده گرفتن timezone در scheduler**
  - محل: `opendl/scheduler.py:102`
  - اثر: `Schedule.tz` هیچ اثری ندارد؛ همه‌چیز UTC.

- [x] **P1-16. ذخیره نشدن last_fired**
  - محل: `opendl/scheduler.py:94,104`، `opendl/store.py:24-27`
  - اثر: بعد از restart، daily/at/interval دوباره fire می‌شوند؛ `at` یک‌باره نیست.

- [x] **P1-17. پشتیبانی نکردن `at=HH:MM`**
  - محل: `opendl/scheduler.py:48-57`
  - اثر: برخلاف docstring، `kind="at"` فقط ISO می‌پذیرد.

- [x] **P1-18. نادیده گرفتن `tui --host/--token`**
  - محل: `opendl/cli.py:297-303`
  - اثر: TUI remote کار نمی‌کند؛ commit آخر ادعای fix کرده ولی شاخهٔ CLI عوض نشده.

- [x] **P1-19. نادیده گرفتن `service --install`**
  - محل: `opendl/cli.py:263-265`
  - اثر: `--install/--dest-dir/--token` هیچ کاری نمی‌کنند.

- [x] **P1-20. نادیده گرفتن فلگ‌های `connect`**
  - محل: `opendl/cli.py:267-269`
  - اثر: `--local-port/--ssh-user/--ssh-port` هیچ تونلی نمی‌سازند.

- [x] **P1-21. hang کردن `wait` روی jobهای PAUSED**
  - محل: `opendl/core.py:476-490`
  - اثر: `opendl wait` تا ابد منتظر می‌ماند.

- [x] **P1-22. بی‌اثر بودن `set_limit` روی job فعال**
  - محل: `opendl/core.py:459-463`
  - اثر: `opendl limit` فقط DB را عوض می‌کند؛ engine در حال اجراRateLimiter خودش را دارد.

- [x] **P1-23. بی‌استفاده بودن queue speed_limit/default_dir + گیر کردن default concurrency**
  - محل: `opendl/core.py:64-66`، `:240-244`، `:325`
  - اثر: speed limit صف بی‌اثر؛ `--max-concurrent` جدید روی DB موجود نادیده گرفته می‌شود.

- [x] **P1-24. باقی ماندن فایل نهایی خراب بعد از checksum/size mismatch**
  - محل: `opendl/engine/http.py:326-343`
  - اثر: فایل خراب با نام نهایی می‌ماند.

- [x] **P1-25. زنده شدن job حذف‌شده**
  - محل: `opendl/core.py:437-457`، `:348`
  - اثر: `remove` روی job فعال، بعد از برگشت engine دوباره رکورد می‌سازد.

- [x] **P1-26. نادیده گرفتن pause/progress در yt-dlp**
  - محل: `opendl/engine/ytdlp.py:34-37`
  - اثر: pause کار نمی‌کند و progress گزارش نمی‌شود.

- [x] **P1-27. fallback خطرناک «جدیدترین فایل» در yt-dlp**
  - محل: `opendl/engine/ytdlp.py:53-56`
  - اثر: ممکن است فایل بی‌ربط return شود.

- [x] **P1-28. نام‌های checksum ناسازگار با aria2**
  - محل: `opendl/engine/aria2.py:60-61`
  - اثر: `sha256`/`sha1`/`sha512` باعث خطای aria2 می‌شوند (`sha-256`/`sha-1`/`sha-512` لازم است).

- [x] **P1-29. torrent/magnet و headers در aria2**
  - محل: `opendl/engine/aria2.py:73-75`
  - اثر: torrent محلی با `addUri` کار نمی‌کند؛ headers نادیده گرفته می‌شود.

- [x] **P1-30. استفاده نشدن از qBittorrent**
  - محل: `opendl/core.py:269-286`، `opendl/engine/qbittorrent.py`
  - اثر: adapter بدون backend/CLI؛ `backend="qbittorrent"` بی‌صدا HTTP می‌شود.

- [x] **P1-31. اعتبارسنجی نشدن ETag/URL در resume**
  - محل: `opendl/core.py:140-167`، `opendl/engine/http.py`
  - اثر: اگر فایل روی سرور عوض شود، resume فایل را بی‌صدا خراب می‌کند.

- [x] **P1-32. حذف فایل بیرون از allowed roots با MCP rm purge**
  - محل: `opendl/mcp_server.py:195-197`
  - اثر: job با `dest` بیرون از roots → حذف فایل بیرونی.

- [x] **P1-33. دستور مستند `opendl fetch URL -o Dir` کار نمی‌کند**
  - محل: `opendl/cli.py:47,87-90`
  - اثر: argparse خطا می‌دهد چون `-o` فقط global است.

- [x] **P1-34. خرابی `file:///C:/...` روی Windows**
  - محل: `opendl/core.py:173`
  - اثر: `OSError [WinError 123]`.

- [x] **P1-35. باقی ماندن query string در نام فایل fallback**
  - محل: `opendl/core.py:148`
  - اثر: نامی مثل `file.zip_token=abc&x=1`.

- [x] **P1-36. پذیرش directory به‌عنوان local file**
  - محل: `opendl/core.py:134`
  - اثر: `PermissionError` نامفهوم.

- [x] **P1-37. خروجی literal `\n` در TUI search**
  - محل: `opendl/tui.py:122`

- [x] **P1-38. پیاده نشدن کلید `/` در TUI**
  - محل: `opendl/tui.py:125-157`

---

## P2 — متوسط/کم

- [x] **P2-39. تست‌های شبکه‌ای/flaky** — `tests/test_mcp.py:44,47` به DNS عمومی وابسته‌اند؛ در محیط با DNS فیلترشده fail می‌شوند.
- [x] **P2-40. تست‌های no-op** — `tests/test_remote.py:43-47` از `or True` استفاده می‌کنند.
- [x] **P2-41. تست نشدن integration** — aria2/ytdlp مستقیم تست می‌شوند، نه از `DownloadManager`.
- [x] **P2-42. `remove` بدون purge فایل نهایی را باقی می‌گذارد** — رفتار مستند/انتظار مشخص شود.
- [x] **P2-43. `opendl fetch` رکورد job را باقی می‌گذارد** — برخلاف docstring «no persistent queue entry».
- [x] **P2-44. نبود `--retries`/`--checksum` global** — docs این‌ها را global نشان می‌دهند ولی فقط روی subcommand هستند.
- [x] **P2-45. `opendl add --confirm` واقعاً تأیید نمی‌گیرد** — فقط پیام چاپ می‌کند.
- [x] **P2-46. `connect_remote` از IPv6 درست پشتیبانی نمی‌کند** — `host.split(":")` ساده است.
- [x] **P2-47. `daemon` اندازهٔ body را محدود نمی‌کند** — memory DoS محلی.
- [x] **P2-48. `RemoteMgr` خطاهای HTTP را مدیریت نمی‌کند** — TUI در صورت down بودن daemon crash می‌کند.
- [x] **P2-49. `mcp_safety` در برابر DNS rebinding آسیب‌پذیر است** — resolve و connect جدا انجام می‌شوند. **وضعیت: مستند شد به‌عنوان ریسک باقی‌مانده** (docstring `mcp_safety` + README)؛ pin کردن IP در `urllib` بدون handler سفارشی انجام نشد. MCP HTTP نباید روی شبکهٔ غیرقابل‌اعتماد expose شود.
- [x] **P2-50. `safe_output_path` symlink داخل root را دنبال می‌کند** — sandbox فقط lexical است.

---

## W — قابلیت‌های مستندشده ولی وصل‌نشده

- [x] **W-1. per-domain rate/auth/proxy/TLS** — rate/auth اکنون از CLI (`--domain-limit`, `--auth`) به `HttpEngine` می‌رسد؛ proxy/TLS per-domain هنوز مصرف نمی‌شود (مستند شد).
- [x] **W-2. BandwidthScheduler / Quota** — فقط helper. **وضعیت: مستند شد (helper-only)** در README/FEATURES_PLAN؛ ادعای wire حذف شد.
- [x] **W-3. GPG/cosign verify** — فقط helper. **وضعیت: مستند شد (helper-only؛ نیازمند باینری خارجی)**.
- [x] **W-4. ffmpeg / yt-dlp post-processing** — helper؛ `post_process` (extract/move/rename/hook) روی completion wire شد. **ffmpeg helper باقی است و مستند شده**.
- [x] **W-5. Watch folder / RSS / profiles / category rules** — helper. **وضعیت: مستند شد (helper-only)**؛ CLI watcher ندارد.
- [x] **W-6. checksum از manifest/companion** — helper. **وضعیت: مستند شد (helper-only)**.
- [x] **W-7. aria2 BitTorrent extras** — `aria2_torrent_args` اکنون در `Aria2Engine` استفاده می‌شود و از `--aria2-arg` / `job.meta["aria2_args"]` قابل تنظیم است.
- [x] **W-8. qBittorrent backend** — `QBittorrentEngine` کامل شد و در `_pick_engine` + CLI backendهای `qbittorrent|qb` wire شد.
- [x] **W-9. notifications / post_process روی completion** — `--webhook` و `job.meta["post_process"]` (extract/move/rename/hook) روی completion اجرا می‌شوند.
- [x] **W-10. هماهنگی مستندات** — README/FEATURES_PLAN/HANDOFF با واقعیت کد sync شدند (helper-onlyها صریحاً مشخص شده‌اند).

---

## برنامهٔ اصلاح

1. **Foundation:** `store.py` (claim/heartbeat/progress/migrations) + `core.py` (status، dest، fetch، wait، queue).
2. **HTTP:** `engine/http.py` + `probe.py` (resume/retry/Content-Range/ETag/cleanup).
3. **Backends:** `engine/aria2.py` + `engine/ytdlp.py` + manager-level checksum.
4. **Scheduler:** `scheduler.py` + persisted `last_fired` + `tz`.
5. **CLI:** remote TUI، service install، connect tunnel، fetch `-o`، pause/resume filters، `--tz`.
6. **Security:** daemon TLS/token، MCP token/rm sandbox، tar extraction.
7. **Wiring:** per-domain، bandwidth/quota، post/notify، aria2 torrent args، qBittorrent، TUI search.
8. **Tests + docs:** regression tests، fix flaky/no-op tests، sync README/FEATURES_PLAN/HANDOFF.

> همهٔ موارد بالا به‌علاوهٔ یافته‌های دور دوم بررسی (`OPENDL_AUDIT_REPORT.md`) اصلاح شدند:
> - **شبکه و پروکسی (`opendl/net.py`):** دور زدن خودکار پروکسی برای loopback (`127.0.0.1`/`localhost`) و فیلتر کردن پروکسی‌های ناسازگار SOCKS در `urllib`؛ پشتیبانی از `--no-proxy`/`--proxy` در `aria2` و `yt-dlp`؛ مصرف `DomainAuth.proxy_for` و `tls_verify_for` و `client_tls` در `probe` و `HttpEngine`.
> - **پایداری `HttpEngine`:** تشخیص truncation وقتی `probe()` ناموفق است (`Content-Length` و `resp.length`)، اعمال `domain_limiter` در single-stream، جلوگیری از نشت `Authorization`/`Cookie` هنگام ریدایرکت بین‌دامنه‌ای، پشتیبانی از ریدایرکت در `GET`، پشتیبانی از Weak ETag در `If-Range`، و پاکسازی تغییر `connections` هنگام resume.
> - **امنیت WebUI و MCP و Daemon:** رفع XSS در `webui.py`، اصلاح اولویت `?token=` بر `localStorage` و فرم ورود Token، الزام توکن HTTP روی loopback در `opendl-mcp --http`، `redirect_guard` در `aria2` و `ytdlp`، مهار `UnsafeUrl` در `opendl_schedule_add`، ایمن‌سازی `opendl://config` و `opendl://jobs/{id}/file`، و validation کد ۴۰۰ در `daemon.py`.
> - **هم‌زمانی، CLI، TUI و پاکسازی:** رفع race در `cancel()`، حفظ اسلات هم‌زمانی و heartbeat در `pause()`، حفظ وضعیت `QUEUED` در shutdown عادی (`stop()`)، محدودکننده سراسری مشترک، حفظ `concurrency` صف `default`، بررسی `checksum` فایل محلی و خطای `post_process`، بازطراحی Live ریسپانسیو TUI (عرض ۸۰ ستون + `termios`/کلیدهای جهت‌نما + کنترل تک‌موردی + تب‌ها) و داشبورد وب پیشرفته (Sparkline، تب‌های Queues/Schedules/Events، تم Dark/Light)، حذف UTF-8 BOM، و پاکسازی فایل‌های اضافه و کدهای مرده.
> - **ارتقای TUI Control Center:** افزوده شدن `opendl/tui_modals.py` و پنل ۵-تب در `opendl/tui.py` (منوی اکشن `m/F2`، مودال افزودن چندتایی/بچ/دانلود نوبتی `s`، ویرایش job، حذف Keep/Purge، بررسی checksum در جزئیات، ساخت و مدیریت صف‌ها و زمان‌بندها، تب Settings با ذخیرهٔ خودکار تنظیمات در جدول `settings` دیتابیس SQLite، محدودیت سرعت خوانا مانند `500K`/`2M`، و پشتیبانی ماوس SGR و اسکرول viewport)، به‌علاوهٔ `--wait`/`--sequential` و `fetch --batch` در CLI و همگام‌سازی کامل `daemon.py` و `remote.py`.
