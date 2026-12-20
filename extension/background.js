// Chrome MV3 service worker loads shared.js via importScripts; Firefox MV3
// event pages load it through manifest background.scripts instead.
if (typeof importScripts === "function") importScripts("shared.js");

const BADGE_CLEAR_ALARM = "opendl-clear-badge";
const _recentIntercepts = new Map();
const _DEDUPE_MS = 10000;

async function applyIdleBadge() {
  try {
    const settings = await getSettings();
    if (!settings.autoIntercept) {
      EXT.action.setBadgeText({ text: "II" });
      EXT.action.setBadgeBackgroundColor({ color: "#b45309" });
    } else if (!settings.token) {
      EXT.action.setBadgeText({ text: "KEY" });
      EXT.action.setBadgeBackgroundColor({ color: "#64748b" });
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
    const stored = await EXT.storage.local.get(["autoIntercept", "sendBrowserHeaders"]);
    const patch = {};
    if (stored.autoIntercept === undefined) patch.autoIntercept = true;
    if (stored.sendBrowserHeaders === undefined) patch.sendBrowserHeaders = true;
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

EXT.contextMenus.onClicked.addListener(async (info) => {
  const url = info.linkUrl || info.pageUrl;
  if (!url || !isSupportedDownloadUrl(url)) {
    setStatusBadge("!", "#b3261e");
    console.warn("OpenDL: skipped unsupported URL:", url);
    return;
  }
  const referer = info.linkUrl && info.pageUrl ? info.pageUrl : "";
  try {
    await sendToOpenDL(url, { referer });
    setStatusBadge("OK", "#137333");
  } catch (error) {
    setStatusBadge("!", "#b3261e");
    console.error("OpenDL:", error.message);
  }
});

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

if (EXT.downloads && EXT.downloads.onCreated) {
  EXT.downloads.onCreated.addListener(async (item) => {
    let paused = false;
    try {
      if (!item || (item.byExtensionId && item.byExtensionId === EXT.runtime.id)) return;
      if (item.state && item.state !== "in_progress") return;

      const url = String(item.finalUrl || item.url || "").trim();
      if (!isSupportedDownloadUrl(url)) return;

      const settings = await getSettings();
      if (!settings.autoIntercept || !settings.token) return;
      if (isSameOriginAsDaemon(url, settings.daemonUrl)) return;

      // Respect per-site exclusions for both the download URL and its referring page
      // (so "Don't catch downloads from this site" also works for CDN links).
      if (isDomainIgnored(url, settings.ignoredDomains)) return;
      if (item.referrer && isDomainIgnored(item.referrer, settings.ignoredDomains)) return;

      const sizeBytes = Number(item.fileSize || item.totalBytes || 0);
      if (settings.minInterceptMB > 0 && sizeBytes > 0 && sizeBytes < settings.minInterceptMB * 1024 * 1024) {
        return;
      }

      const now = Date.now();
      _pruneRecentIntercepts(now);
      if (_recentIntercepts.has(url)) return;
      _recentIntercepts.set(url, now);

      // Pause Chrome's download immediately so small files do not race to completion
      // while we hand the URL off to the local OpenDL daemon.
      if (EXT.downloads.pause) {
        try {
          await EXT.downloads.pause(item.id);
          paused = true;
        } catch (_) {}
      }

      await sendToOpenDL(url, { referer: item.referrer || "", settings });
      await _safeCancelAndEraseBrowserDownload(item.id);
      setStatusBadge("OK", "#137333");
    } catch (error) {
      if (paused) await _safeResumeBrowserDownload(item.id);
      setStatusBadge("!", "#b3261e");
      console.error("OpenDL intercept:", error.message);
    }
  });
}
