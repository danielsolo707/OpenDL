const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const reqId = params.get("req") || "";

let decided = false;
let wakePromise = null;
let freshSettings = null;
let currentRec = null;
let userEditedFilename = false;
let resolvedFilename = "";
let knownSizeBytes = 0;
let freeDiskBytes = 0;
let presetDirs = [];
let recentDirs = [];
let dupInfo = { exists: false };
let selectedDupMode = "";
let dupCheckTimer = null;

function setStatus(message, kind = "") {
  const el = $("status");
  el.textContent = message || "";
  el.className = kind ? `dl-foot-status ${kind}` : "dl-foot-status";
}

function renderSizeLine() {
  const el = $("sizeInfo");
  const sizePart = knownSizeBytes > 0 ? formatBytes(knownSizeBytes) : "Unknown";
  const diskPart = freeDiskBytes > 0 ? ` (Disk space: ${formatBytes(freeDiskBytes)})` : "";
  el.textContent = `Size: ${sizePart}${diskPart}`;
  const isLow = knownSizeBytes > 0 && freeDiskBytes > 0 && knownSizeBytes > freeDiskBytes;
  el.classList.toggle("low-disk", isLow);
}

function updatePrimaryBtnLabel() {
  const lbl = $("startBtnLbl");
  if (!lbl) return;
  if (!dupInfo || !dupInfo.exists) {
    lbl.textContent = "Download";
    return;
  }
  if (selectedDupMode === "resume") lbl.textContent = "Resume";
  else if (selectedDupMode === "overwrite") lbl.textContent = "Overwrite";
  else if (selectedDupMode === "rename") lbl.textContent = "Download copy";
  else if (selectedDupMode === "dashboard") lbl.textContent = "Open Dashboard";
  else lbl.textContent = "Download";
}

function renderDuplicateBanner() {
  const banner = $("dupBanner");
  const actions = $("dupActions");
  actions.textContent = "";
  if (!dupInfo || !dupInfo.exists) {
    selectedDupMode = "";
    banner.classList.remove("show");
    updatePrimaryBtnLabel();
    return;
  }
  const kind = dupInfo.kind || "file_exists";
  const fn = dupInfo.filename || $("filename").value.trim() || "This file";
  const sug = dupInfo.suggested_name || "";
  const exSize = Number(dupInfo.existing_size || 0);
  const sizeStr = exSize > 0 ? ` (${formatBytes(exSize)})` : "";

  if (kind === "active") {
    $("dupTitle").textContent = "Already downloading";
    $("dupSub").textContent = `${fn} is already ${dupInfo.status || "in progress"}.`;
    if (!["dashboard", "rename"].includes(selectedDupMode)) selectedDupMode = "dashboard";
  } else if (kind === "incomplete") {
    $("dupTitle").textContent = "Incomplete download exists";
    $("dupSub").textContent = `${fn} was ${dupInfo.status || "paused"}${dupInfo.progress ? ` at ${Math.round(dupInfo.progress)}%` : ""}.`;
    if (!["resume", "overwrite", "rename"].includes(selectedDupMode)) selectedDupMode = "resume";
  } else {
    $("dupTitle").textContent = "File already exists";
    $("dupSub").textContent = `${fn}${sizeStr} already exists in this folder.`;
    if (!["rename", "overwrite"].includes(selectedDupMode)) selectedDupMode = "rename";
  }

  const addPill = (mode, label) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = selectedDupMode === mode ? "dup-pill selected" : "dup-pill";
    b.textContent = label;
    b.addEventListener("click", () => {
      selectedDupMode = mode;
      renderDuplicateBanner();
    });
    actions.appendChild(b);
  };

  if (kind === "active") {
    addPill("dashboard", "Open Dashboard");
    addPill("rename", sug ? `Save as "${sug}"` : "Download copy");
  } else if (kind === "incomplete") {
    addPill("resume", "Resume existing");
    addPill("overwrite", "Overwrite");
    addPill("rename", sug ? `Save as "${sug}"` : "Save as copy");
  } else {
    addPill("rename", sug ? `Save as "${sug}"` : "Save as copy");
    addPill("overwrite", "Overwrite");
  }

  if (dupInfo.existing_path || dupInfo.job_id) {
    const showBtn = document.createElement("button");
    showBtn.type = "button";
    showBtn.className = "dup-pill";
    showBtn.textContent = "Show file";
    showBtn.addEventListener("click", () => {
      EXT.runtime.sendMessage({
        type: "OPENDL_OPEN_FOLDER",
        jobId: dupInfo.job_id || "",
        path: dupInfo.existing_path || "",
      });
    });
    actions.appendChild(showBtn);
  }

  banner.classList.add("show");
  updatePrimaryBtnLabel();
}

function scheduleDuplicateCheck() {
  clearTimeout(dupCheckTimer);
  dupCheckTimer = setTimeout(async () => {
    if (!currentRec) return;
    try {
      const r = await EXT.runtime.sendMessage({
        type: "OPENDL_CHECK_DUPLICATE",
        reqId,
        url: currentRec.url,
        destDir: $("destDir").value.trim(),
        filename: $("filename").value.trim(),
      });
      if (r && r.ok && r.data) {
        dupInfo = r.data;
        renderDuplicateBanner();
      }
    } catch (_) {}
  }, 180);
}

function renderDirMenu() {
  const menu = $("dirMenu");
  menu.textContent = "";
  const merged = [];
  const seen = new Set();
  for (const dir of [...recentDirs, ...presetDirs]) {
    const clean = String(dir || "").trim();
    if (!clean) continue;
    const key = clean.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(clean);
  }
  for (const dir of merged.slice(0, 8)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "path-opt mono";
    btn.textContent = dir;
    btn.title = dir;
    btn.addEventListener("click", () => {
      $("destDir").value = dir;
      menu.classList.remove("open");
      refreshDiskFree(dir);
      scheduleDuplicateCheck();
    });
    menu.appendChild(btn);
  }
}

async function saveRecentDir(dir) {
  const clean = String(dir || "").trim();
  if (!clean) return;
  try {
    const next = [clean, ...recentDirs.filter((d) => d.toLowerCase() !== clean.toLowerCase())].slice(0, 6);
    recentDirs = next;
    await EXT.storage.local.set({ recentDirs: next });
  } catch (_) {}
}

async function refreshDiskFree(dirPath) {
  if (!freshSettings) return;
  try {
    const r = await api("/api/disk_free", { method: "POST", body: JSON.stringify({ path: dirPath || "" }) }, freshSettings);
    if (r && r.ok) {
      if (Number(r.free_disk_bytes) > 0) freeDiskBytes = Number(r.free_disk_bytes);
      if (Array.isArray(r.presets)) presetDirs = r.presets;
      renderDirMenu();
      renderSizeLine();
    }
  } catch (_) {}
}

async function decide(action) {
  if (decided) return;
  if (action === "opendl" && dupInfo && dupInfo.exists && selectedDupMode === "dashboard") {
    decided = true;
    await EXT.runtime.sendMessage({ type: "OPENDL_CONFIRM_DECISION", reqId, action: "cancel" });
    await EXT.runtime.sendMessage({ type: "OPENDL_OPEN_DASHBOARD" });
    window.close();
    return;
  }

  decided = true;
  $("startBtn").disabled = true;
  $("cancelBtn").disabled = true;
  $("dirMenu").classList.remove("open");

  if (action === "opendl") {
    setStatus("Starting download…");
    if (wakePromise) {
      await wakePromise.catch(() => null);
    }
  }
  try {
    const chosenDir = $("destDir").value.trim();
    if (action === "opendl" && chosenDir) {
      await saveRecentDir(chosenDir);
    }
    const explicitFilename = (userEditedFilename || resolvedFilename)
      ? $("filename").value.trim()
      : "";
    const onDup = dupInfo && dupInfo.exists ? (selectedDupMode || "rename") : "rename";
    const res = await EXT.runtime.sendMessage({
      type: "OPENDL_CONFIRM_DECISION",
      reqId,
      action,
      filename: explicitFilename,
      destDir: chosenDir,
      paused: Boolean($("startPaused").checked),
      onDuplicate: onDup,
    });
    if (res && res.ok) {
      window.close();
      return;
    }
    decided = false;
    $("startBtn").disabled = false;
    $("cancelBtn").disabled = false;
    setStatus((res && res.error) || "Could not start download.", "err");
  } catch (err) {
    decided = false;
    $("startBtn").disabled = false;
    $("cancelBtn").disabled = false;
    setStatus(err.message || "Could not start download.", "err");
  }
}

async function init() {
  if (!reqId) {
    setStatus("Download request expired.", "err");
    return;
  }
  const [settings, storedExtra, res] = await Promise.all([
    getSettings(),
    EXT.storage.local.get(["recentDirs"]),
    EXT.runtime.sendMessage({ type: "OPENDL_GET_CONFIRM", reqId }),
  ]);
  if (Array.isArray(storedExtra?.recentDirs)) {
    recentDirs = storedExtra.recentDirs;
  }
  if (!res || !res.ok || !res.data) {
    setStatus("Download prompt expired.", "err");
    return;
  }
  currentRec = res.data;
  if (currentRec.hasRealFilename && currentRec.filename) {
    resolvedFilename = currentRec.filename;
  }
  knownSizeBytes = Number(currentRec.sizeBytes || 0);
  $("filename").value = currentRec.filename || "";
  if (settings.destDir) $("destDir").value = settings.destDir;
  renderSizeLine();
  renderDirMenu();
  $("startBtn").focus();

  wakePromise = EXT.runtime
    .sendMessage({
      type: "OPENDL_PROBE_CONFIRM",
      reqId,
      destDir: $("destDir").value.trim(),
    })
    .then(async (info) => {
      if (info && info.ok) {
        const curSet = await getSettings();
        freshSettings = curSet;
        if (info.downloadDir && !$("destDir").value.trim()) {
          $("destDir").value = info.downloadDir;
        }
        if (info.filename && !userEditedFilename) {
          resolvedFilename = info.filename;
          $("filename").value = info.filename;
        }
        if (Number(info.size) > 0) knownSizeBytes = Number(info.size);
        if (Number(info.freeDiskBytes) > 0) freeDiskBytes = Number(info.freeDiskBytes);
        if (Array.isArray(info.presets)) presetDirs = info.presets;
        if (info.duplicate) {
          dupInfo = info.duplicate;
          renderDuplicateBanner();
        }
        renderDirMenu();
        renderSizeLine();
      } else {
        setStatus((info && info.error) || "OpenDL unavailable — run `opendl setup` once.", "err");
      }
      return info;
    })
    .catch(() => null);
}

$("filename").addEventListener("input", () => {
  userEditedFilename = true;
  scheduleDuplicateCheck();
});

$("destDir").addEventListener("change", () => {
  refreshDiskFree($("destDir").value.trim());
  scheduleDuplicateCheck();
});

$("dirDropBtn").addEventListener("click", (ev) => {
  ev.stopPropagation();
  renderDirMenu();
  $("dirMenu").classList.toggle("open");
});

document.addEventListener("click", (ev) => {
  if (!ev.target.closest(".path-combo")) {
    $("dirMenu").classList.remove("open");
  }
});

$("browseBtn").addEventListener("click", async () => {
  $("dirMenu").classList.remove("open");
  $("browseBtn").disabled = true;
  try {
    const r = await EXT.runtime.sendMessage({
      type: "OPENDL_PICK_FOLDER",
      initialDir: $("destDir").value.trim(),
    });
    if (r && r.ok && r.path) {
      $("destDir").value = r.path;
      if (Number(r.free_disk_bytes) > 0) {
        freeDiskBytes = Number(r.free_disk_bytes);
        renderSizeLine();
      }
      await saveRecentDir(r.path);
      renderDirMenu();
      scheduleDuplicateCheck();
    }
  } catch (err) {
    setStatus(err.message || "Could not open folder picker.", "err");
  } finally {
    $("browseBtn").disabled = false;
  }
});

$("startBtn").addEventListener("click", () => decide("opendl"));
$("cancelBtn").addEventListener("click", () => decide("cancel"));
$("closeBtn").addEventListener("click", () => decide("cancel"));

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !decided) {
    ev.preventDefault();
    decide("opendl");
  } else if (ev.key === "Escape" && !decided) {
    if ($("dirMenu").classList.contains("open")) {
      $("dirMenu").classList.remove("open");
    } else {
      ev.preventDefault();
      decide("cancel");
    }
  }
});

// Keep fallback popup window snapped to fixed dimensions if resized.
let _resizeSnapTimer = null;
window.addEventListener("resize", () => {
  if (!EXT || !EXT.windows || !EXT.windows.getCurrent || !EXT.windows.update) return;
  clearTimeout(_resizeSnapTimer);
  _resizeSnapTimer = setTimeout(async () => {
    try {
      const cur = await EXT.windows.getCurrent();
      if (cur && cur.id != null && (Math.abs((cur.width || 0) - 580) > 4 || Math.abs((cur.height || 0) - 342) > 4)) {
        await EXT.windows.update(cur.id, { width: 580, height: 342 });
      }
    } catch (_) {}
  }, 60);
});

init().catch((e) => setStatus(e.message, "err"));
