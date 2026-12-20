// Chrome MV3 service worker loads shared.js via importScripts; Firefox MV3
// event pages load it through manifest background.scripts instead.
if (typeof importScripts === "function") importScripts("shared.js");

const BADGE_CLEAR_ALARM = "opendl-clear-badge";
const _recentIntercepts = new Map();
const _DEDUPE_MS = 10000;
const _pendingConfirms = new Map();
const FALLBACK_WIN_W = 580;
const FALLBACK_WIN_H = 342;

async function applyIdleBadge() {
  try {
    const settings = await getSettings();
    if (!settings.autoIntercept) {
      EXT.action.setBadgeText({ text: "II" });
      EXT.action.setBadgeBackgroundColor({ color: "#b45309" });
    } else {
      EXT.action.setBadgeText({ text: "" });
    }
  } catch (_) {}
}

function setStatusBadge(text, color) {
  try {
    EXT.action.setBadgeText({ text });
    EXT.action.setBadgeBackgroundColor({ color });
  } catch (_) {}
  // Restore the idle badge quickly when awake, plus an alarm fallback so a
  // sleeping MV3 service worker cannot leave a transient OK/! badge stuck.
  setTimeout(applyIdleBadge, 4000);
  if (EXT.alarms && EXT.alarms.create) {
    try {
      EXT.alarms.create(BADGE_CLEAR_ALARM, { delayInMinutes: 0.5 });
    } catch (_) {}
  }
}

async function showDesktopNotification(title, message, notifId = null, settingsOverride = null) {
  if (!EXT || !EXT.notifications || !EXT.notifications.create) return;
  try {
    const settings = settingsOverride || await getSettings();
    if (!settings.showNotifications) return;
    const id = notifId || `opendl-${Date.now()}`;
    EXT.notifications.create(id, {
      type: "basic",
      iconUrl: "icons/icon-128.png",
      title: String(title || "OpenDL"),
      message: String(message || ""),
    });
  } catch (_) {}
}

if (EXT.notifications && EXT.notifications.onClicked) {
  EXT.notifications.onClicked.addListener(async (notifId) => {
    try {
      await openSignedInDashboard();
      if (EXT.notifications.clear) await EXT.notifications.clear(notifId);
    } catch (_) {}
  });
}

if (EXT.alarms && EXT.alarms.onAlarm) {
  EXT.alarms.onAlarm.addListener((alarm) => {
    if (alarm && alarm.name === BADGE_CLEAR_ALARM) applyIdleBadge();
  });
}

if (EXT.storage && EXT.storage.onChanged) {
  EXT.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && (changes.autoIntercept || changes.token)) {
      applyIdleBadge();
    }
  });
}

function registerContextMenus() {
  if (!EXT.contextMenus) return;
  EXT.contextMenus.removeAll(() => {
    EXT.contextMenus.create(
      { id: "opendl-link", title: "Download with OpenDL", contexts: ["link"] },
      () => void (EXT.runtime && EXT.runtime.lastError)
    );
    EXT.contextMenus.create(
      { id: "opendl-page", title: "Send page URL to OpenDL", contexts: ["page"] },
      () => void (EXT.runtime && EXT.runtime.lastError)
    );
  });
}

async function ensureDefaults() {
  try {
    const stored = await EXT.storage.local.get([
      "autoIntercept",
      "sendBrowserHeaders",
      "showNotifications",
      "confirmBeforeDownload",
    ]);
    const patch = {};
    if (stored.autoIntercept === undefined) patch.autoIntercept = true;
    if (stored.sendBrowserHeaders === undefined) patch.sendBrowserHeaders = true;
    if (stored.showNotifications === undefined) patch.showNotifications = true;
    if (stored.confirmBeforeDownload === undefined) patch.confirmBeforeDownload = true;
    if (Object.keys(patch).length) await EXT.storage.local.set(patch);
  } catch (_) {}
}

EXT.runtime.onInstalled.addListener(() => {
  registerContextMenus();
  ensureDefaults().then(applyIdleBadge);
});

if (EXT.runtime.onStartup) {
  EXT.runtime.onStartup.addListener(applyIdleBadge);
}

applyIdleBadge();

function _pruneRecentIntercepts(now) {
  for (const [k, ts] of _recentIntercepts.entries()) {
    if (now - ts > _DEDUPE_MS) _recentIntercepts.delete(k);
  }
}

async function _safeResumeBrowserDownload(id) {
  try {
    if (EXT.downloads.resume) await EXT.downloads.resume(id);
  } catch (_) {}
}

async function _safeCancelAndEraseBrowserDownload(id) {
  try {
    await EXT.downloads.cancel(id);
  } catch (_) {}
  try {
    await EXT.downloads.erase({ id });
  } catch (_) {}
}

async function _fallbackToBrowserDownload(url) {
  try {
    if (EXT.downloads && EXT.downloads.download && isSupportedDownloadUrl(url)) {
      await EXT.downloads.download({ url });
    }
  } catch (_) {}
}

async function _savePendingConfirm(reqId, record) {
  _pendingConfirms.set(reqId, record);
  if (EXT.storage && EXT.storage.session) {
    try {
      await EXT.storage.session.set({ [`confirm:${reqId}`]: record });
    } catch (_) {}
  }
}

async function _getPendingConfirm(reqId) {
  if (_pendingConfirms.has(reqId)) return _pendingConfirms.get(reqId);
  if (EXT.storage && EXT.storage.session) {
    try {
      const res = await EXT.storage.session.get([`confirm:${reqId}`]);
      return (res && res[`confirm:${reqId}`]) || null;
    } catch (_) {}
  }
  return null;
}

async function _deletePendingConfirm(reqId) {
  _pendingConfirms.delete(reqId);
  if (EXT.storage && EXT.storage.session) {
    try {
      await EXT.storage.session.remove(`confirm:${reqId}`);
    } catch (_) {}
  }
}

async function _getReadySettings() {
  const settings = await getSettings();
  const ready = await ensureDaemonReady({ forceWake: true });
  if (!ready || !ready.ok) {
    throw new Error((ready && ready.error) || "OpenDL unavailable — run `opendl setup` once.");
  }
  return {
    ready,
    fresh: { ...settings, daemonUrl: ready.daemonUrl, token: ready.token },
  };
}

async function _sendOverlayToTab(tabId, message) {
  try {
    const ack = await EXT.tabs.sendMessage(tabId, message);
    if (ack && ack.shown) return true;
  } catch (_) {
    // Tab was likely already open before extension install/reload: inject dynamically now.
    if (EXT.scripting && EXT.scripting.executeScript) {
      try {
        await EXT.scripting.executeScript({
          target: { tabId },
          files: ["overlay_dialog.js"],
        });
        const ack2 = await EXT.tabs.sendMessage(tabId, message);
        if (ack2 && ack2.shown) return true;
      } catch (__) {}
    }
  }
  return false;
}

async function _tryShowInPageDialog(rec) {
  if (!EXT.tabs || !EXT.tabs.query || !EXT.tabs.sendMessage) return false;
  try {
    const [activeTabs, allTabs, settings, storedExtra] = await Promise.all([
      EXT.tabs.query({ active: true, lastFocusedWindow: true }).catch(() => []),
      EXT.tabs.query({ lastFocusedWindow: true }).catch(() => []),
      getSettings(),
      EXT.storage.local.get(["recentDirs"]).catch(() => ({})),
    ]);
    const message = {
      type: "OPENDL_SHOW_DOWNLOAD_DIALOG",
      rec,
      defaultDir: settings.destDir || "",
      recentDirs: Array.isArray(storedExtra?.recentDirs) ? storedExtra.recentDirs : [],
    };
    const candidates = [];
    const seenIds = new Set();
    const addCandidate = (t) => {
      if (!t || t.id == null || seenIds.has(t.id) || !t.url || !isSupportedDownloadUrl(t.url)) return;
      seenIds.add(t.id);
      candidates.push(t);
    };
    for (const t of activeTabs || []) addCandidate(t);
    if (rec.referrer) {
      for (const t of allTabs || []) {
        if (t && t.url && t.url === rec.referrer) addCandidate(t);
      }
      const refHost = extractHostname(rec.referrer);
      if (refHost) {
        for (const t of allTabs || []) {
          if (t && t.url && extractHostname(t.url) === refHost) addCandidate(t);
        }
      }
    }
    for (const t of allTabs || []) addCandidate(t);

    for (const tab of candidates) {
      if (await _sendOverlayToTab(tab.id, message)) {
        if (!tab.active && EXT.tabs.update) {
          await EXT.tabs.update(tab.id, { active: true }).catch(() => {});
        }
        return true;
      }
    }
    return false;
  } catch (_) {
    return false;
  }
}

async function _openFallbackPopupWindow(rec) {
  if (!EXT.windows || !EXT.windows.create) return false;
  const win = await EXT.windows.create({
    url: EXT.runtime.getURL(`confirm.html?req=${encodeURIComponent(rec.reqId)}`),
    type: "popup",
    width: FALLBACK_WIN_W,
    height: FALLBACK_WIN_H,
    focused: true,
  });
  if (win && win.id != null) {
    rec.windowId = win.id;
    await _savePendingConfirm(rec.reqId, rec);
  }
  return true;
}

if (EXT.windows && EXT.windows.onRemoved) {
  EXT.windows.onRemoved.addListener(async (winId) => {
    for (const [reqId, rec] of _pendingConfirms.entries()) {
      if (rec && rec.windowId === winId) {
        await _deletePendingConfirm(reqId);
      }
    }
  });
}

if (EXT.runtime && EXT.runtime.onMessage) {
  EXT.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== "object") return undefined;

    if (msg.type === "OPENDL_GET_PAIR_STATUS") {
      getSettings()
        .then((s) => sendResponse({ paired: Boolean(s.token), daemonUrl: s.daemonUrl }))
        .catch(() => sendResponse({ paired: false, daemonUrl: DEFAULT_DAEMON }));
      return true;
    }

    if (msg.type === "OPENDL_SAVE_PAIR") {
      (async () => {
        try {
          const daemonUrl = normalizeDaemon(msg.daemonUrl);
          const token = String(msg.token || "").trim();
          if (!token) throw new Error("Missing daemon token.");
          const cur = await getSettings();
          const candidate = { ...cur, daemonUrl, token };
          await api("/api/version", {}, candidate);
          await EXT.storage.local.set({ daemonUrl, token });
          try {
            if (EXT.storage.session) await EXT.storage.session.remove("token");
          } catch (_) {}
          await applyIdleBadge();
          setStatusBadge("OK", "#137333");
          sendResponse({ ok: true, daemonUrl });
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Pairing failed" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_ENSURE_DAEMON") {
      ensureDaemonReady({ forceWake: msg.forceWake !== false })
        .then((res) => sendResponse(res))
        .catch((err) => sendResponse({ ok: false, error: (err && err.message) || "Unavailable" }));
      return true;
    }

    if (msg.type === "OPENDL_PROBE_CONFIRM") {
      (async () => {
        try {
          const rec = await _getPendingConfirm(String(msg.reqId || ""));
          if (!rec) {
            sendResponse({ ok: false, error: "Download prompt expired." });
            return;
          }
          const { ready, fresh } = await _getReadySettings();
          const meta = { origin: "web", actor: "browser-extension" };
          if (fresh.sendBrowserHeaders) {
            meta.browser_headers = true;
            const ref = sanitizeReferer(rec.referrer);
            if (ref) meta.referer = ref;
            const ua = sanitizeHeaderValue(
              typeof navigator !== "undefined" ? navigator.userAgent : "",
              512
            );
            if (ua) meta.user_agent = ua;
          }
          if (fresh.sendCookies) {
            const ck = await getCookiesForUrl(rec.url);
            if (ck) meta.cookie = ck;
          }
          const [dfRes, prRes] = await Promise.all([
            api("/api/disk_free", { method: "POST", body: JSON.stringify({ path: msg.destDir || "" }) }, fresh).catch(() => null),
            api(
              "/api/probe",
              {
                method: "POST",
                body: JSON.stringify({
                  url: rec.url,
                  dest_dir: msg.destDir || undefined,
                  filename: rec.hasRealFilename ? rec.filename : undefined,
                  meta,
                }),
              },
              fresh
            ).catch(() => null),
          ]);
          const pdata = (prRes && prRes.ok && prRes.data) || {};
          let dup = pdata.duplicate || null;
          if (!dup) {
            const chk = await api(
              "/api/check_duplicate",
              {
                method: "POST",
                body: JSON.stringify({
                  url: rec.url,
                  dest_dir: msg.destDir || pdata.download_dir || ready.downloadDir || "",
                  filename: pdata.filename || rec.filename || "",
                }),
              },
              fresh
            ).catch(() => null);
            dup = (chk && chk.ok && chk.data) || { exists: false };
          }
          sendResponse({
            ok: true,
            downloadDir: pdata.download_dir || ready.downloadDir || "",
            filename: pdata.filename || "",
            size: Number(pdata.size || 0),
            freeDiskBytes: Number(pdata.free_disk_bytes || (dfRes && dfRes.free_disk_bytes) || 0),
            presets: Array.isArray(pdata.presets) ? pdata.presets : (Array.isArray(dfRes?.presets) ? dfRes.presets : []),
            duplicate: dup,
          });
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Unavailable" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_CHECK_DUPLICATE") {
      (async () => {
        try {
          const rec = msg.reqId ? await _getPendingConfirm(String(msg.reqId)) : null;
          const { fresh } = await _getReadySettings();
          const res = await api(
            "/api/check_duplicate",
            {
              method: "POST",
              body: JSON.stringify({
                url: msg.url || (rec && rec.url) || "",
                dest_dir: msg.destDir || "",
                filename: msg.filename || "",
              }),
            },
            fresh
          );
          sendResponse(res);
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Failed" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_OPEN_FOLDER") {
      (async () => {
        try {
          const { fresh } = await _getReadySettings();
          const body = {};
          if (msg.jobId) body.id = String(msg.jobId);
          else if (msg.path) body.path = String(msg.path);
          const res = await api("/api/open_folder", { method: "POST", body: JSON.stringify(body) }, fresh);
          sendResponse(res);
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Failed" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_DISK_FREE") {
      (async () => {
        try {
          const { fresh } = await _getReadySettings();
          const res = await api(
            "/api/disk_free",
            { method: "POST", body: JSON.stringify({ path: msg.path || "" }) },
            fresh
          );
          sendResponse(res);
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Failed" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_PICK_FOLDER") {
      (async () => {
        try {
          const { fresh } = await _getReadySettings();
          const res = await api(
            "/api/pick_folder",
            { method: "POST", body: JSON.stringify({ initial_dir: msg.initialDir || "" }) },
            fresh
          );
          if (res && res.ok && res.path) {
            try {
              const stored = await EXT.storage.local.get(["recentDirs"]);
              const cur = Array.isArray(stored?.recentDirs) ? stored.recentDirs : [];
              const next = [res.path, ...cur.filter((d) => d.toLowerCase() !== res.path.toLowerCase())].slice(0, 6);
              await EXT.storage.local.set({ recentDirs: next });
            } catch (_) {}
          }
          sendResponse(res);
        } catch (err) {
          sendResponse({ ok: false, error: (err && err.message) || "Could not open folder picker" });
        }
      })();
      return true;
    }

    if (msg.type === "OPENDL_OPEN_DASHBOARD") {
      openSignedInDashboard()
        .then(() => sendResponse({ ok: true }))
        .catch((err) => sendResponse({ ok: false, error: (err && err.message) || "Failed" }));
      return true;
    }

    if (msg.type === "OPENDL_GET_CONFIRM") {
      _getPendingConfirm(String(msg.reqId || ""))
        .then((rec) => sendResponse({ ok: Boolean(rec), data: rec }))
        .catch(() => sendResponse({ ok: false }));
      return true;
    }

    if (msg.type === "OPENDL_CONFIRM_DECISION") {
      (async () => {
        const reqId = String(msg.reqId || "");
        const rec = await _getPendingConfirm(reqId);
        if (!rec) {
          sendResponse({ ok: false, error: "Download prompt expired." });
          return;
        }
        await _deletePendingConfirm(reqId);
        try {
          if (msg.action === "opendl") {
            const settings = await getSettings();
            const chosenDir = msg.destDir !== undefined ? String(msg.destDir).trim() : settings.destDir;
            if (chosenDir) {
              try {
                const stored = await EXT.storage.local.get(["recentDirs"]);
                const cur = Array.isArray(stored?.recentDirs) ? stored.recentDirs : [];
                const next = [chosenDir, ...cur.filter((d) => d.toLowerCase() !== chosenDir.toLowerCase())].slice(0, 6);
                await EXT.storage.local.set({ recentDirs: next });
              } catch (_) {}
            }
            const explicitName = msg.filename && String(msg.filename).trim() ? String(msg.filename).trim() : undefined;
            const added = await sendToOpenDL(rec.url, {
              referer: rec.referrer || "",
              destDir: chosenDir,
              filename: explicitName,
              paused: Boolean(msg.paused),
              onDuplicate: msg.onDuplicate || undefined,
              settings,
            });
            setStatusBadge("OK", "#137333");
            const addedJob = Array.isArray(added?.data) && added.data[0] ? added.data[0] : null;
            await showDesktopNotification(
              msg.paused ? "Queued (paused) in OpenDL" : "Downloading in OpenDL",
              explicitName || (addedJob && addedJob.filename) || rec.filename || rec.url,
              null,
              settings
            );
            sendResponse({ ok: true });
          } else {
            sendResponse({ ok: true });
          }
        } catch (err) {
          await _fallbackToBrowserDownload(rec.url);
          setStatusBadge("!", "#b3261e");
          sendResponse({ ok: false, error: (err && err.message) || "Failed to start in OpenDL" });
        }
      })();
      return true;
    }

    return undefined;
  });
}

EXT.contextMenus.onClicked.addListener(async (info) => {
  const url = info.linkUrl || info.pageUrl;
  if (!url || !isSupportedDownloadUrl(url)) {
    setStatusBadge("!", "#b3261e");
    console.warn("OpenDL: skipped unsupported URL:", url);
    return;
  }
  const referer = info.linkUrl && info.pageUrl ? info.pageUrl : "";
  try {
    const settings = await getSettings();
    await sendToOpenDL(url, { referer, settings });
    setStatusBadge("OK", "#137333");
    await showDesktopNotification("Downloading in OpenDL", guessFilenameFromItem(null, url), null, settings);
  } catch (error) {
    setStatusBadge("!", "#b3261e");
    await showDesktopNotification("OpenDL error", error.message || "Could not send link");
    console.error("OpenDL:", error.message);
  }
});

if (EXT.downloads && EXT.downloads.onCreated) {
  EXT.downloads.onCreated.addListener((item) => {
    if (!item || (item.byExtensionId && item.byExtensionId === EXT.runtime.id)) return;
    if (item.state && item.state !== "in_progress") return;

    const url = String(item.finalUrl || item.url || "").trim();
    if (!isSupportedDownloadUrl(url)) return;

    // Pause synchronously BEFORE any async await so Chrome cannot race ahead
    // and finish small/medium downloads while we read settings.
    let paused = false;
    let pauseOp = Promise.resolve();
    if (EXT.downloads.pause) {
      try {
        pauseOp = Promise.resolve(EXT.downloads.pause(item.id))
          .then(() => { paused = true; })
          .catch(() => {});
      } catch (_) {}
    }

    (async () => {
      try {
        const settings = await getSettings();
        const shouldSkip =
          !settings.autoIntercept ||
          isSameOriginAsDaemon(url, settings.daemonUrl) ||
          isDomainIgnored(url, settings.ignoredDomains) ||
          Boolean(item.referrer && isDomainIgnored(item.referrer, settings.ignoredDomains));

        const sizeBytes = Number(item.fileSize || item.totalBytes || 0);
        const tooSmall =
          settings.minInterceptMB > 0 &&
          sizeBytes > 0 &&
          sizeBytes < settings.minInterceptMB * 1024 * 1024;

        const now = Date.now();
        _pruneRecentIntercepts(now);
        const isDuplicate = _recentIntercepts.has(url);

        if (shouldSkip || tooSmall || isDuplicate) {
          await pauseOp;
          if (paused) await _safeResumeBrowserDownload(item.id);
          return;
        }
        _recentIntercepts.set(url, now);

        // Immediately cancel and erase Chrome's download so the browser NEVER
        // downloads a duplicate copy in parallel with OpenDL.
        await pauseOp;
        await _safeCancelAndEraseBrowserDownload(item.id);

        const rawBrowserPath = String(item.filename || "").trim();
        const hasRealFilename = Boolean(rawBrowserPath);
        const suggestedName = guessFilenameFromItem(item, url);

        if (settings.confirmBeforeDownload) {
          ensureDaemonReady({ forceWake: true }).catch(() => {});
          const reqId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
          const rec = {
            reqId,
            url,
            referrer: item.referrer || "",
            filename: suggestedName,
            hasRealFilename,
            sizeBytes,
            windowId: null,
          };
          await _savePendingConfirm(reqId, rec);

          // Try frameless, fixed-size Shadow DOM Sea Glass modal directly in the active tab
          // (works identically across Chrome, Edge, Brave, Opera, Vivaldi, and Firefox).
          // Fall back cleanly to the edge-to-edge popup window on non-web/chrome:// tabs.
          const shownInPage = await _tryShowInPageDialog(rec);
          if (!shownInPage) {
            await _openFallbackPopupWindow(rec);
          }
          return;
        }

        await sendToOpenDL(url, { referer: item.referrer || "", settings });
        setStatusBadge("OK", "#137333");
        await showDesktopNotification(
          "Downloading in OpenDL",
          sizeBytes > 0 ? `${suggestedName} (${formatBytes(sizeBytes)})` : suggestedName,
          null,
          settings
        );
      } catch (error) {
        await _fallbackToBrowserDownload(url);
        setStatusBadge("!", "#b3261e");
        await showDesktopNotification(
          "OpenDL unavailable — using browser",
          error && error.message ? error.message : "Run `opendl setup` once to enable automatic background start."
        );
        console.error("OpenDL intercept:", error.message);
      }
    })();
  });
}
