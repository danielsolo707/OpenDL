// Chrome MV3 service worker loads shared.js via importScripts; Firefox MV3
// event pages load it through manifest background.scripts instead.
if (typeof importScripts === "function") importScripts("shared.js");

const BADGE_CLEAR_ALARM = "opendl-clear-badge";
const _recentIntercepts = new Map();
const _DEDUPE_MS = 10000;

function _clearBadge() {
  try {
    EXT.action.setBadgeText({ text: "" });
  } catch (_) {}
}

function setStatusBadge(text, color) {
  try {
    EXT.action.setBadgeText({ text });
    EXT.action.setBadgeBackgroundColor({ color });
  } catch (_) {}
  // Immediate clear when the worker stays awake, plus an alarm fallback so a
  // sleeping MV3 service worker cannot leave a stale badge stuck forever.
  setTimeout(_clearBadge, 4000);
  if (EXT.alarms && EXT.alarms.create) {
    try {
      EXT.alarms.create(BADGE_CLEAR_ALARM, { delayInMinutes: 0.5 });
    } catch (_) {}
  }
}

if (EXT.alarms && EXT.alarms.onAlarm) {
  EXT.alarms.onAlarm.addListener((alarm) => {
    if (alarm && alarm.name === BADGE_CLEAR_ALARM) _clearBadge();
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

EXT.runtime.onInstalled.addListener(registerContextMenus);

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

if (EXT.downloads && EXT.downloads.onCreated) {
  EXT.downloads.onCreated.addListener(async (item) => {
    try {
      if (!item || item.byExtensionId === EXT.runtime.id) return;
      const settings = await getSettings();
      if (!settings.autoIntercept || !settings.token) return;

      const url = String(item.finalUrl || item.url || "").trim();
      if (!isSupportedDownloadUrl(url) || isLoopbackUrl(url)) return;
      if (isDomainIgnored(url, settings.ignoredDomains)) return;

      const sizeBytes = Number(item.fileSize || item.totalBytes || 0);
      if (settings.minInterceptMB > 0 && sizeBytes > 0 && sizeBytes < settings.minInterceptMB * 1024 * 1024) {
        return;
      }

      const now = Date.now();
      _pruneRecentIntercepts(now);
      if (_recentIntercepts.has(url)) return;
      _recentIntercepts.set(url, now);

      await sendToOpenDL(url, { referer: item.referrer || "" });
      // Cancel and remove the browser download only after OpenDL accepted it
      // (fail-open so a stopped daemon never causes a lost download).
      try {
        await EXT.downloads.cancel(item.id);
      } catch (_) {}
      try {
        await EXT.downloads.erase({ id: item.id });
      } catch (_) {}
      setStatusBadge("OK", "#137333");
    } catch (error) {
      setStatusBadge("!", "#b3261e");
      console.error("OpenDL intercept:", error.message);
    }
  });
}
