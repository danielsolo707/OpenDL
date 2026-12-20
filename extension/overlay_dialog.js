// Cross-browser frameless, fixed-size Shadow DOM "New download" modal (Chrome, Edge, Brave, Opera, Vivaldi, Firefox).
// Dormant (0 DOM nodes, 0 timers) until background.js sends OPENDL_SHOW_DOWNLOAD_DIALOG.
// Never receives or handles daemon tokens; all daemon calls go through background.js via runtime.sendMessage.
(function () {
  if (globalThis.__opendlOverlayDialogLoaded) return;
  globalThis.__opendlOverlayDialogLoaded = true;
  const EXT = globalThis.browser || globalThis.chrome;
  if (!EXT || !EXT.runtime || !EXT.runtime.onMessage) return;

  const HOST_ID = "__opendl_download_modal_host__";
  let activeCleanup = null;

  function formatBytes(bytes) {
    const n = Number(bytes) || 0;
    if (n <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let val = n;
    let i = 0;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i += 1;
    }
    return `${val >= 10 || i === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[i]}`;
  }

  function sendMsg(payload) {
    return new Promise((resolve) => {
      try {
        const maybe = EXT.runtime.sendMessage(payload, (resp) => {
          void (EXT.runtime && EXT.runtime.lastError);
          resolve(resp || null);
        });
        if (maybe && typeof maybe.then === "function") {
          maybe.then((r) => resolve(r || null), () => resolve(null));
        }
      } catch (_) {
        resolve(null);
      }
    });
  }

  const MODAL_CSS = `
    :host {
      all: initial;
      position: fixed !important;
      inset: 0 !important;
      z-index: 2147483647 !important;
      display: grid !important;
      place-items: center !important;
      font-family: 'Segoe UI Variable', 'Segoe UI', system-ui, -apple-system, BlinkMacSystemFont, sans-serif !important;
      font-size: 13px !important;
      line-height: 1.45 !important;
      color: #eaf0ff !important;
      -webkit-font-smoothing: antialiased;
      color-scheme: dark;
    }
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    .backdrop {
      position: fixed;
      inset: 0;
      background: rgba(4, 7, 16, 0.56);
      backdrop-filter: blur(4px);
      -webkit-backdrop-filter: blur(4px);
      display: grid;
      place-items: center;
      padding: 16px;
      animation: fadeIn .14s cubic-bezier(.16, 1, .3, 1);
    }
    @keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
    @keyframes popIn {
      from { opacity: 0; transform: translateY(6px) scale(.97); }
      to   { opacity: 1; transform: translateY(0) scale(1); }
    }
    .dialog {
      width: 580px;
      max-width: calc(100vw - 32px);
      border-radius: 18px;
      border: 1px solid rgba(255, 255, 255, .12);
      background:
        radial-gradient(ellipse 80% 70% at 22% 6%, rgba(138, 155, 255, .14), transparent 62%),
        radial-gradient(ellipse 65% 60% at 88% 96%, rgba(56, 232, 223, .08), transparent 64%),
        linear-gradient(168deg, #161e34 0%, #0c1121 100%);
      color: #eaf0ff;
      box-shadow:
        0 24px 64px -12px rgba(0, 0, 0, .72),
        0 0 0 1px rgba(138, 155, 255, .10),
        inset 0 1px 0 rgba(255, 255, 255, .18);
      padding: 20px 24px 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      animation: popIn .18s cubic-bezier(.16, 1, .3, 1);
      user-select: none;
    }
    .head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
    }
    .title-wrap {
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .logo {
      width: 24px;
      height: 24px;
      border-radius: 7px;
      flex: none;
      display: block;
    }
    .title {
      font-size: 16.5px;
      font-weight: 700;
      letter-spacing: -.02em;
      color: #eaf0ff;
    }
    button { font: inherit; color: inherit; border: 0; background: none; cursor: pointer; }
    button:focus-visible, input:focus-visible {
      outline: 2px solid #8d9bff;
      outline-offset: 2px;
    }
    .close-btn {
      width: 28px;
      height: 28px;
      border-radius: 8px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      color: rgba(234, 240, 255, .58);
      transition: background .14s, color .14s;
    }
    .close-btn:hover { background: rgba(255, 255, 255, .08); color: #eaf0ff; }
    .body { display: flex; flex-direction: column; gap: 12px; }
    .field { display: flex; flex-direction: column; gap: 6px; }
    .field label {
      font-size: 11.5px;
      font-weight: 600;
      color: rgba(234, 240, 255, .74);
      letter-spacing: .01em;
    }
    .mono {
      font-family: 'Cascadia Mono', 'Consolas', ui-monospace, SFMono-Regular, monospace;
      font-variant-numeric: tabular-nums;
    }
    input[type="text"] {
      width: 100%;
      height: 36px;
      padding: 0 11px;
      border-radius: 10px;
      border: 1px solid rgba(255, 255, 255, .11);
      background: rgba(4, 7, 16, .58);
      color: #eaf0ff;
      font: inherit;
      font-size: 13px;
      outline: none;
      transition: border-color .16s, box-shadow .16s, background .16s;
      user-select: text;
    }
    input[type="text"]::placeholder { color: rgba(234, 240, 255, .36); }
    input[type="text"]:focus {
      border-color: #8d9bff;
      box-shadow: 0 0 0 3px rgba(141, 155, 255, .20);
      background: rgba(4, 7, 16, .76);
    }
    .path-row { display: flex; align-items: center; gap: 8px; position: relative; }
    .path-combo { position: relative; flex: 1; min-width: 0; display: flex; align-items: center; }
    .path-combo input { padding-right: 34px; }
    .path-caret {
      position: absolute;
      right: 4px;
      top: 50%;
      transform: translateY(-50%);
      width: 28px;
      height: 28px;
      border-radius: 7px;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      color: rgba(234, 240, 255, .58);
      transition: background .14s, color .14s;
    }
    .path-caret:hover { background: rgba(255, 255, 255, .08); color: #eaf0ff; }
    .path-menu {
      position: absolute;
      left: 0;
      right: 0;
      top: calc(100% + 5px);
      z-index: 40;
      padding: 5px;
      border-radius: 12px;
      border: 1px solid rgba(255, 255, 255, .13);
      background: linear-gradient(168deg, #18223a 0%, #0d1324 100%);
      box-shadow: 0 14px 36px rgba(0, 0, 0, .65), inset 0 1px 0 rgba(255, 255, 255, .14);
      display: none;
      flex-direction: column;
      gap: 2px;
      max-height: 150px;
      overflow-y: auto;
    }
    .path-menu.open { display: flex; }
    .path-opt {
      width: 100%;
      padding: 7px 10px;
      border-radius: 8px;
      text-align: left;
      font-size: 12px;
      color: rgba(234, 240, 255, .86);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      transition: background .12s, color .12s;
    }
    .path-opt:hover { background: rgba(141, 155, 255, .22); color: #fff; }
    .dup-banner {
      display: none;
      flex-direction: column;
      gap: 8px;
      padding: 10px 12px;
      border-radius: 12px;
      border: 1px solid rgba(251, 191, 36, .34);
      background:
        radial-gradient(ellipse 80% 70% at 15% 10%, rgba(251, 191, 36, .12), transparent 65%),
        linear-gradient(168deg, rgba(61, 47, 22, .82) 0%, rgba(38, 28, 13, .88) 100%);
      box-shadow: inset 0 1px 0 rgba(255, 244, 214, .14);
      color: #fff4d6;
    }
    .dup-banner.show { display: flex; }
    .dup-top {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 12.5px;
      font-weight: 600;
    }
    .dup-ico { color: #fbbf24; flex: none; }
    .dup-sub {
      font-size: 11.5px;
      color: rgba(255, 244, 214, .76);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .dup-actions {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }
    .dup-pill {
      height: 27px;
      padding: 0 10px;
      border-radius: 8px;
      font-size: 11.5px;
      font-weight: 600;
      border: 1px solid rgba(255, 244, 214, .20);
      background: rgba(7, 10, 18, .42);
      color: #fff4d6;
      display: inline-flex;
      align-items: center;
      gap: 5px;
      transition: background .14s, border-color .14s, color .14s;
    }
    .dup-pill:hover {
      background: rgba(251, 191, 36, .18);
      border-color: rgba(251, 191, 36, .55);
    }
    .dup-pill.selected {
      background: rgba(251, 191, 36, .24);
      border-color: #fbbf24;
      color: #fff9e6;
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, .18);
    }
    .glass-btn {
      border-radius: 10px;
      border: 1px solid rgba(255, 255, 255, .11);
      background:
        radial-gradient(ellipse 80% 70% at 24% 8%, rgba(255, 255, 255, .10), transparent 64%),
        linear-gradient(168deg, #161e34 0%, #0c1121 100%);
      color: #eaf0ff;
      box-shadow: 0 6px 18px -6px rgba(0, 0, 0, .50), inset 0 1px 0 rgba(255, 255, 255, .16);
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 7px;
      font-size: 12.5px;
      font-weight: 600;
      transition: border-color .16s, transform .18s cubic-bezier(.34, 1.5, .64, 1), box-shadow .16s, opacity .14s;
    }
    .glass-btn:hover:not(:disabled) {
      transform: translateY(-1px);
      border-color: rgba(141, 155, 255, .52);
    }
    .glass-btn:active:not(:disabled) { transform: translateY(1px) scale(.97); }
    .glass-btn:disabled { opacity: .5; cursor: default; }
    .icon-btn { width: 36px; height: 36px; flex: none; }
    .primary-btn {
      background:
        radial-gradient(ellipse 80% 70% at 24% 8%, rgba(255, 255, 255, .14), transparent 64%),
        linear-gradient(168deg, #333b7a 0%, #1f2454 100%);
      color: #f2f4ff;
      border-color: rgba(141, 155, 255, .48);
      box-shadow: 0 6px 18px -6px rgba(90, 108, 255, .46), inset 0 1px 0 rgba(255, 255, 255, .24);
      font-weight: 700;
      min-width: 132px;
      height: 36px;
      padding: 0 16px;
    }
    .primary-btn:hover:not(:disabled) {
      border-color: rgba(56, 232, 223, .62);
      box-shadow: 0 8px 22px -6px rgba(90, 108, 255, .60), inset 0 1px 0 rgba(255, 255, 255, .30);
    }
    .cancel-btn { min-width: 86px; height: 36px; padding: 0 14px; }
    .meta-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding-top: 2px;
    }
    .chk-wrap {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 12.5px;
      font-weight: 500;
      color: rgba(234, 240, 255, .78);
      cursor: pointer;
    }
    .chk-wrap input[type="checkbox"] {
      appearance: none;
      -webkit-appearance: none;
      width: 16px;
      height: 16px;
      border-radius: 5px;
      border: 1px solid rgba(255, 255, 255, .24);
      background: rgba(4, 7, 16, .58);
      display: inline-grid;
      place-items: center;
      cursor: pointer;
      transition: background .14s, border-color .14s;
    }
    .chk-wrap input[type="checkbox"]::after {
      content: '';
      width: 9px;
      height: 5px;
      border-left: 2px solid #070a12;
      border-bottom: 2px solid #070a12;
      transform: rotate(-45deg) translateY(-1px) scale(0);
      transition: transform .12s cubic-bezier(.16, 1, .3, 1);
    }
    .chk-wrap input[type="checkbox"]:checked { background: #38e8df; border-color: #38e8df; }
    .chk-wrap input[type="checkbox"]:checked::after { transform: rotate(-45deg) translateY(-1px) scale(1); }
    .size-info { font-size: 12px; color: rgba(234, 240, 255, .58); text-align: right; white-space: nowrap; }
    .size-info.low { color: #fbbf24; }
    .foot {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      padding-top: 12px;
      border-top: 1px solid rgba(255, 255, 255, .07);
    }
    .status {
      font-size: 11.5px;
      color: rgba(234, 240, 255, .58);
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .status.err { color: #fb7185; }
    .foot-btns { display: flex; align-items: center; gap: 8px; flex: none; }
    svg.i {
      width: 15px;
      height: 15px;
      flex: none;
      fill: none;
      stroke: currentColor;
      stroke-width: 1.85;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
  `;

  function showDownloadDialog(payload) {
    if (activeCleanup) {
      activeCleanup(false);
    }
    const existing = document.getElementById(HOST_ID);
    if (existing) existing.remove();

    const rec = payload.rec || {};
    let decided = false;
    let userEditedFilename = false;
    let resolvedFilename = rec.hasRealFilename && rec.filename ? String(rec.filename) : "";
    let knownSize = Number(rec.sizeBytes || 0);
    let freeDisk = 0;
    let recentDirs = Array.isArray(payload.recentDirs) ? payload.recentDirs.slice() : [];
    let presetDirs = [];
    let dupInfo = { exists: false };
    let selectedDupMode = ""; // "rename" | "overwrite" | "resume" | "dashboard"
    let dupCheckTimer = null;

    const host = document.createElement("div");
    host.id = HOST_ID;
    const shadow = host.attachShadow({ mode: "closed" });

    const style = document.createElement("style");
    style.textContent = MODAL_CSS;
    shadow.appendChild(style);

    const backdrop = document.createElement("div");
    backdrop.className = "backdrop";
    backdrop.innerHTML = `
      <div class="dialog" role="dialog" aria-modal="true" aria-label="New download">
        <div class="head">
          <div class="title-wrap">
            <svg class="logo" viewBox="0 0 32 32" aria-hidden="true">
              <defs><linearGradient id="odlG" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#8a9bff"/><stop offset="100%" stop-color="#38e8df"/></linearGradient></defs>
              <rect width="32" height="32" rx="8" fill="#0b1224"/>
              <path d="M16 6v13m0 0-5-5m5 5 5-5M8 23h16" stroke="url(#odlG)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
            </svg>
            <div class="title">New download</div>
          </div>
          <button id="closeBtn" class="close-btn" type="button" title="Close (Esc)" aria-label="Close">
            <svg class="i" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>
          </button>
        </div>

        <div class="body">
          <div class="field">
            <label for="destDir">Save to</label>
            <div class="path-row">
              <div class="path-combo">
                <input id="destDir" class="mono" type="text" placeholder="Loading default folder…">
                <button id="dirDropBtn" class="path-caret" type="button" title="Recent &amp; preset folders" aria-label="Choose preset folder">
                  <svg class="i" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>
                </button>
                <div id="dirMenu" class="path-menu" role="listbox"></div>
              </div>
              <button id="browseBtn" class="glass-btn icon-btn" type="button" title="Browse folder…">
                <svg class="i" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>
              </button>
            </div>
          </div>

          <div class="field">
            <label for="filename">File name</label>
            <input id="filename" type="text" placeholder="Resolving file name…">
          </div>

          <div id="dupBanner" class="dup-banner" role="alert">
            <div class="dup-top">
              <svg class="i dup-ico" viewBox="0 0 24 24"><path d="M12 9v4m0 4h.01M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/></svg>
              <span id="dupTitle">File already exists</span>
            </div>
            <div id="dupSub" class="dup-sub"></div>
            <div id="dupActions" class="dup-actions"></div>
          </div>

          <div class="meta-row">
            <label class="chk-wrap">
              <input id="startPaused" type="checkbox">
              <span>Start paused</span>
            </label>
            <div id="sizeInfo" class="size-info mono">Size: checking…</div>
          </div>
        </div>

        <div class="foot">
          <div id="status" class="status" role="status"></div>
          <div class="foot-btns">
            <button id="cancelBtn" class="glass-btn cancel-btn" type="button">Cancel</button>
            <button id="startBtn" class="glass-btn primary-btn" type="button">
              <svg class="i" viewBox="0 0 24 24"><path d="M12 4v12m0 0-4.5-4.5M12 16l4.5-4.5M5 20h14"/></svg>
              <span id="startBtnLbl">Download</span>
            </button>
          </div>
        </div>
      </div>
    `;
    shadow.appendChild(backdrop);

    const $ = (id) => shadow.getElementById(id);
    const destInput = $("destDir");
    const fnInput = $("filename");
    const pausedChk = $("startPaused");
    const sizeInfo = $("sizeInfo");
    const statusEl = $("status");
    const dirMenu = $("dirMenu");
    const startBtn = $("startBtn");
    const startBtnLbl = $("startBtnLbl");
    const cancelBtn = $("cancelBtn");
    const browseBtn = $("browseBtn");
    const dupBanner = $("dupBanner");
    const dupTitle = $("dupTitle");
    const dupSub = $("dupSub");
    const dupActions = $("dupActions");

    function setStatus(msg, isErr) {
      statusEl.textContent = msg || "";
      statusEl.className = isErr ? "status err" : "status";
    }

    function renderSize() {
      const sPart = knownSize > 0 ? formatBytes(knownSize) : "Unknown";
      const dPart = freeDisk > 0 ? ` (Disk space: ${formatBytes(freeDisk)})` : "";
      sizeInfo.textContent = `Size: ${sPart}${dPart}`;
      sizeInfo.classList.toggle("low", knownSize > 0 && freeDisk > 0 && knownSize > freeDisk);
    }

    function updatePrimaryButtonLabel() {
      if (!dupInfo || !dupInfo.exists) {
        startBtnLbl.textContent = "Download";
        return;
      }
      if (selectedDupMode === "resume") startBtnLbl.textContent = "Resume";
      else if (selectedDupMode === "overwrite") startBtnLbl.textContent = "Overwrite";
      else if (selectedDupMode === "rename") startBtnLbl.textContent = "Download copy";
      else if (selectedDupMode === "dashboard") startBtnLbl.textContent = "Open Dashboard";
      else startBtnLbl.textContent = "Download";
    }

    function renderDuplicateBanner() {
      dupActions.textContent = "";
      if (!dupInfo || !dupInfo.exists) {
        selectedDupMode = "";
        dupBanner.classList.remove("show");
        updatePrimaryButtonLabel();
        return;
      }

      const kind = dupInfo.kind || "file_exists";
      const fn = dupInfo.filename || fnInput.value.trim() || "This file";
      const sug = dupInfo.suggested_name || "";
      const exSize = Number(dupInfo.existing_size || 0);
      const sizeStr = exSize > 0 ? ` (${formatBytes(exSize)})` : "";

      if (kind === "active") {
        dupTitle.textContent = "Already downloading";
        dupSub.textContent = `${fn} is already ${dupInfo.status || "in progress"}${dupInfo.progress ? ` (${Math.round(dupInfo.progress)}%)` : ""}.`;
        if (!["dashboard", "rename"].includes(selectedDupMode)) selectedDupMode = "dashboard";
      } else if (kind === "incomplete") {
        dupTitle.textContent = "Incomplete download exists";
        dupSub.textContent = `${fn} was ${dupInfo.status || "paused"}${dupInfo.progress ? ` at ${Math.round(dupInfo.progress)}%` : ""}.`;
        if (!["resume", "overwrite", "rename"].includes(selectedDupMode)) selectedDupMode = "resume";
      } else {
        dupTitle.textContent = "File already exists";
        dupSub.textContent = `${fn}${sizeStr} already exists in this folder.`;
        if (!["rename", "overwrite"].includes(selectedDupMode)) selectedDupMode = "rename";
      }

      const addModePill = (mode, label) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = selectedDupMode === mode ? "dup-pill selected" : "dup-pill";
        b.textContent = label;
        b.addEventListener("click", () => {
          selectedDupMode = mode;
          renderDuplicateBanner();
        });
        dupActions.appendChild(b);
      };

      if (kind === "active") {
        addModePill("dashboard", "Open Dashboard");
        addModePill("rename", sug ? `Save as "${sug}"` : "Download copy");
      } else if (kind === "incomplete") {
        addModePill("resume", "Resume existing");
        addModePill("overwrite", "Overwrite");
        addModePill("rename", sug ? `Save as "${sug}"` : "Save as copy");
      } else {
        addModePill("rename", sug ? `Save as "${sug}"` : "Save as copy");
        addModePill("overwrite", "Overwrite");
      }

      if (dupInfo.existing_path || dupInfo.job_id) {
        const showBtn = document.createElement("button");
        showBtn.type = "button";
        showBtn.className = "dup-pill";
        showBtn.textContent = "Show file";
        showBtn.addEventListener("click", () => {
          sendMsg({
            type: "OPENDL_OPEN_FOLDER",
            jobId: dupInfo.job_id || "",
            path: dupInfo.existing_path || "",
          });
        });
        dupActions.appendChild(showBtn);
      }

      dupBanner.classList.add("show");
      updatePrimaryButtonLabel();
    }

    function scheduleDuplicateCheck() {
      clearTimeout(dupCheckTimer);
      dupCheckTimer = setTimeout(async () => {
        const res = await sendMsg({
          type: "OPENDL_CHECK_DUPLICATE",
          reqId: rec.reqId,
          url: rec.url,
          destDir: destInput.value.trim(),
          filename: fnInput.value.trim(),
        });
        if (res && res.ok && res.data && host.isConnected) {
          dupInfo = res.data;
          renderDuplicateBanner();
        }
      }, 180);
    }

    function renderDirMenu() {
      dirMenu.textContent = "";
      const seen = new Set();
      const merged = [];
      for (const dir of [...recentDirs, ...presetDirs]) {
        const clean = String(dir || "").trim();
        if (!clean) continue;
        const k = clean.toLowerCase();
        if (seen.has(k)) continue;
        seen.add(k);
        merged.push(clean);
      }
      for (const dir of merged.slice(0, 8)) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "path-opt mono";
        btn.textContent = dir;
        btn.title = dir;
        btn.addEventListener("click", () => {
          destInput.value = dir;
          dirMenu.classList.remove("open");
          refreshDiskFree(dir);
          scheduleDuplicateCheck();
        });
        dirMenu.appendChild(btn);
      }
    }

    async function refreshDiskFree(dir) {
      const r = await sendMsg({ type: "OPENDL_DISK_FREE", path: dir || "" });
      if (r && r.ok) {
        if (Number(r.free_disk_bytes) > 0) freeDisk = Number(r.free_disk_bytes);
        if (Array.isArray(r.presets)) presetDirs = r.presets;
        renderDirMenu();
        renderSize();
      }
    }

    function onKeyDown(ev) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        ev.stopPropagation();
        if (dirMenu.classList.contains("open")) {
          dirMenu.classList.remove("open");
        } else {
          decide("cancel");
        }
      } else if (ev.key === "Enter" && !decided) {
        ev.preventDefault();
        ev.stopPropagation();
        decide("opendl");
      }
    }

    function cleanup(notifyCancel) {
      clearTimeout(dupCheckTimer);
      window.removeEventListener("keydown", onKeyDown, true);
      if (host.parentNode) host.parentNode.removeChild(host);
      activeCleanup = null;
      if (notifyCancel && !decided && rec.reqId) {
        decided = true;
        sendMsg({ type: "OPENDL_CONFIRM_DECISION", reqId: rec.reqId, action: "cancel" });
      }
    }
    activeCleanup = cleanup;

    async function decide(action) {
      if (decided) return;
      if (action === "opendl" && dupInfo && dupInfo.exists && selectedDupMode === "dashboard") {
        decided = true;
        cleanup(false);
        sendMsg({ type: "OPENDL_CONFIRM_DECISION", reqId: rec.reqId, action: "cancel" });
        sendMsg({ type: "OPENDL_OPEN_DASHBOARD" });
        return;
      }

      decided = true;
      startBtn.disabled = true;
      cancelBtn.disabled = true;
      dirMenu.classList.remove("open");

      if (action === "cancel") {
        cleanup(false);
        sendMsg({ type: "OPENDL_CONFIRM_DECISION", reqId: rec.reqId, action: "cancel" });
        return;
      }

      setStatus("Starting download…", false);
      const explicitFilename = (userEditedFilename || resolvedFilename)
        ? fnInput.value.trim()
        : "";
      const onDup = dupInfo && dupInfo.exists ? (selectedDupMode || "rename") : "rename";
      const res = await sendMsg({
        type: "OPENDL_CONFIRM_DECISION",
        reqId: rec.reqId,
        action: "opendl",
        filename: explicitFilename,
        destDir: destInput.value.trim(),
        paused: Boolean(pausedChk.checked),
        onDuplicate: onDup,
      });
      if (res && res.ok) {
        cleanup(false);
        return;
      }
      decided = false;
      startBtn.disabled = false;
      cancelBtn.disabled = false;
      setStatus((res && res.error) || "Could not start download.", true);
    }

    fnInput.value = rec.filename || "";
    if (payload.defaultDir) destInput.value = payload.defaultDir;
    renderSize();
    renderDirMenu();

    fnInput.addEventListener("input", () => {
      userEditedFilename = true;
      scheduleDuplicateCheck();
    });
    destInput.addEventListener("change", () => {
      refreshDiskFree(destInput.value.trim());
      scheduleDuplicateCheck();
    });
    $("dirDropBtn").addEventListener("click", (ev) => {
      ev.stopPropagation();
      renderDirMenu();
      dirMenu.classList.toggle("open");
    });
    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop) {
        decide("cancel");
        return;
      }
      if (!ev.composedPath().includes(dirMenu) && ev.target !== $("dirDropBtn")) {
        dirMenu.classList.remove("open");
      }
    });
    browseBtn.addEventListener("click", async () => {
      dirMenu.classList.remove("open");
      browseBtn.disabled = true;
      const r = await sendMsg({ type: "OPENDL_PICK_FOLDER", initialDir: destInput.value.trim() });
      browseBtn.disabled = false;
      if (r && r.ok && r.path) {
        destInput.value = r.path;
        if (Number(r.free_disk_bytes) > 0) {
          freeDisk = Number(r.free_disk_bytes);
          renderSize();
        }
        recentDirs = [r.path, ...recentDirs.filter((d) => d.toLowerCase() !== r.path.toLowerCase())].slice(0, 6);
        renderDirMenu();
        scheduleDuplicateCheck();
      } else if (r && !r.ok && r.error) {
        setStatus(r.error, true);
      }
    });
    startBtn.addEventListener("click", () => decide("opendl"));
    cancelBtn.addEventListener("click", () => decide("cancel"));
    $("closeBtn").addEventListener("click", () => decide("cancel"));
    window.addEventListener("keydown", onKeyDown, true);

    (document.documentElement || document.body).appendChild(host);
    startBtn.focus();

    sendMsg({
      type: "OPENDL_PROBE_CONFIRM",
      reqId: rec.reqId,
      destDir: destInput.value.trim(),
    }).then((info) => {
      if (!info || !host.isConnected) return;
      if (!info.ok) {
        setStatus(info.error || "OpenDL unavailable — run `opendl setup` once.", true);
        return;
      }
      if (info.downloadDir && !destInput.value.trim()) destInput.value = info.downloadDir;
      if (info.filename && !userEditedFilename) {
        resolvedFilename = info.filename;
        fnInput.value = info.filename;
      }
      if (Number(info.size) > 0) knownSize = Number(info.size);
      if (Number(info.freeDiskBytes) > 0) freeDisk = Number(info.freeDiskBytes);
      if (Array.isArray(info.presets)) presetDirs = info.presets;
      if (info.duplicate) {
        dupInfo = info.duplicate;
        renderDuplicateBanner();
      }
      renderDirMenu();
      renderSize();
    });
  }

  EXT.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== "object") return undefined;
    if (msg.type === "OPENDL_SHOW_DOWNLOAD_DIALOG") {
      try {
        showDownloadDialog(msg);
        sendResponse({ shown: true });
      } catch (_) {
        sendResponse({ shown: false });
      }
      return true;
    }
    return undefined;
  });
})();
