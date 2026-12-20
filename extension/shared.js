const DEFAULT_DAEMON = "http://127.0.0.1:1700";
const NATIVE_HOST_NAME = "com.opendl.native_host";
const EXT = globalThis.browser || globalThis.chrome;
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]", "::1"]);

function isLoopbackHost(hostname) {
  return LOOPBACK_HOSTS.has(String(hostname || "").toLowerCase());
}

function normalizeDaemon(value) {
  const url = new URL(String(value || DEFAULT_DAEMON).trim() || DEFAULT_DAEMON);
  if (!isLoopbackHost(url.hostname)) {
    throw new Error("For safety, the extension only connects to a loopback OpenDL daemon.");
  }
  if (!["http:", "https:"].includes(url.protocol)) {
    throw new Error("Daemon URL must use http or https.");
  }
  return url.origin;
}

function isSupportedDownloadUrl(value) {
  try {
    const url = new URL(String(value || "").trim());
    return url.protocol === "http:" || url.protocol === "https:";
  } catch (_) {
    return false;
  }
}

function isSameOriginAsDaemon(rawUrl, daemonOrigin) {
  try {
    return new URL(String(rawUrl || "").trim()).origin === new URL(daemonOrigin).origin;
  } catch (_) {
    return false;
  }
}

function extractHostname(rawUrl) {
  try {
    const url = new URL(String(rawUrl || "").trim());
    if (url.protocol !== "http:" && url.protocol !== "https:") return "";
    return url.hostname.toLowerCase();
  } catch (_) {
    return "";
  }
}

function sanitizeReferer(value) {
  const raw = String(value || "").trim();
  if (!raw || raw.length > 2048 || /[\r\n]/.test(raw)) return "";
  return isSupportedDownloadUrl(raw) ? raw : "";
}

function sanitizeHeaderValue(value, maxLen) {
  const raw = String(value || "").trim();
  if (!raw || raw.length > maxLen || /[\r\n\0]/.test(raw)) return "";
  return raw;
}

function guessFilenameFromItem(item, rawUrl) {
  const rawPath = String((item && item.filename) || "").trim();
  if (rawPath) {
    const parts = rawPath.replace(/\\/g, "/").split("/");
    const last = parts[parts.length - 1];
    if (last) return last;
  }
  try {
    const u = new URL(String(rawUrl || ""));
    const seg = decodeURIComponent(u.pathname.replace(/\/+$/, "").split("/").pop() || "");
    if (seg) return seg;
  } catch (_) {}
  return "download";
}

function parseIgnoredDomains(raw) {
  const list = Array.isArray(raw) ? raw : String(raw || "").split(/[\s,;]+/);
  return Array.from(
    new Set(
      list
        .map((entry) => String(entry || "").trim().toLowerCase().replace(/^\*?\./, ""))
        .filter(Boolean)
    )
  );
}

function isDomainIgnored(rawUrl, ignoredRaw) {
  const ignored = parseIgnoredDomains(ignoredRaw);
  if (!ignored.length) return false;
  try {
    const host = new URL(String(rawUrl || "")).hostname.toLowerCase();
    return ignored.some((domain) => host === domain || host.endsWith("." + domain));
  } catch (_) {
    return false;
  }
}

function isSiteExcluded(rawHost, ignoredRaw) {
  const host = String(rawHost || "").trim().toLowerCase().replace(/^\*?\./, "");
  if (!host) return false;
  const ignored = parseIgnoredDomains(ignoredRaw);
  return ignored.some((domain) => host === domain || host.endsWith("." + domain));
}

function toggleIgnoredDomain(ignoredRaw, rawHost) {
  const host = String(rawHost || "").trim().toLowerCase().replace(/^\*?\./, "");
  const list = parseIgnoredDomains(ignoredRaw);
  if (!host) return { list, excluded: false };
  const exactIdx = list.indexOf(host);
  if (exactIdx >= 0) {
    list.splice(exactIdx, 1);
    return { list, excluded: false };
  }
  list.push(host);
  return { list, excluded: true };
}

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

async function nativeCall(message) {
  if (!EXT || !EXT.runtime || !EXT.runtime.sendNativeMessage) {
    throw new Error("Native Messaging API is unavailable.");
  }
  return new Promise((resolve, reject) => {
    try {
      const maybePromise = EXT.runtime.sendNativeMessage(NATIVE_HOST_NAME, message, (resp) => {
        const err = EXT.runtime && EXT.runtime.lastError;
        if (err) {
          reject(new Error(err.message || "OpenDL native host unavailable"));
        } else {
          resolve(resp);
        }
      });
      if (maybePromise && typeof maybePromise.then === "function") {
        maybePromise.then(resolve, reject);
      }
    } catch (err) {
      reject(err);
    }
  });
}

async function hasCookiePermission() {
  if (!EXT || !EXT.permissions || !EXT.permissions.contains) return false;
  try {
    return await EXT.permissions.contains({
      permissions: ["cookies"],
      origins: ["http://*/*", "https://*/*"],
    });
  } catch (_) {
    try {
      return await EXT.permissions.contains({ permissions: ["cookies"] });
    } catch (__) {
      return false;
    }
  }
}

async function requestCookiePermission() {
  if (!EXT || !EXT.permissions || !EXT.permissions.request) return false;
  try {
    return await EXT.permissions.request({
      permissions: ["cookies"],
      origins: ["http://*/*", "https://*/*"],
    });
  } catch (_) {
    try {
      return await EXT.permissions.request({ permissions: ["cookies"] });
    } catch (__) {
      return false;
    }
  }
}

async function getCookiesForUrl(url) {
  if (!EXT || !EXT.cookies || !EXT.cookies.getAll || !isSupportedDownloadUrl(url)) return "";
  try {
    const list = await EXT.cookies.getAll({ url });
    if (!Array.isArray(list) || !list.length) return "";
    const pairs = [];
    for (const c of list) {
      if (c && c.name) pairs.push(`${c.name}=${c.value || ""}`);
    }
    return sanitizeHeaderValue(pairs.join("; "), 16384);
  } catch (_) {
    return "";
  }
}

async function getSettings() {
  const stored = await EXT.storage.local.get([
    "daemonUrl",
    "queue",
    "destDir",
    "token",
    "sendBrowserHeaders",
    "sendCookies",
    "autoIntercept",
    "confirmBeforeDownload",
    "showNotifications",
    "minInterceptMB",
    "ignoredDomains",
  ]);
  let token = stored.token || "";
  // Migrate tokens saved by older builds in session storage into persistent
  // extension-local storage so users are not signed out on every browser restart.
  if (!token && EXT.storage.session) {
    try {
      const session = await EXT.storage.session.get(["token"]);
      if (session && session.token) {
        token = session.token;
        await EXT.storage.local.set({ token });
        await EXT.storage.session.remove("token");
      }
    } catch (_) {
      // session storage is unavailable or already gone; ignore.
    }
  }
  const minMB = Number(stored.minInterceptMB);
  return {
    daemonUrl: normalizeDaemon(stored.daemonUrl),
    queue: String(stored.queue || "default").trim() || "default",
    destDir: String(stored.destDir || "").trim(),
    token,
    sendBrowserHeaders: stored.sendBrowserHeaders !== false,
    sendCookies: Boolean(stored.sendCookies),
    // Catch downloads by default (FDM/IDM-style); only paused when explicitly set to false.
    autoIntercept: stored.autoIntercept !== false,
    // Show the instant Start Download popup by default unless explicitly disabled.
    confirmBeforeDownload: stored.confirmBeforeDownload !== false,
    showNotifications: stored.showNotifications !== false,
    minInterceptMB: Number.isFinite(minMB) && minMB > 0 ? minMB : 0,
    ignoredDomains: String(stored.ignoredDomains || ""),
  };
}

async function api(path, options = {}, settingsOverride = null) {
  const settings = settingsOverride || await getSettings();
  if (!settings.token) {
    throw new Error("OpenDL daemon not connected yet.");
  }
  const daemonUrl = normalizeDaemon(settings.daemonUrl);
  const response = await fetch(daemonUrl + path, {
    ...options,
    headers: {
      "Authorization": `Bearer ${settings.token}`,
      "Content-Type": "application/json",
      "X-OpenDL-CSRF": "1",
      ...(options.headers || {}),
    },
  });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) {
    throw new Error("Token rejected (401).");
  }
  if (!response.ok || data.ok === false) {
    throw new Error(data.error || `OpenDL daemon returned HTTP ${response.status}`);
  }
  return data;
}

let _ensureInFlight = null;

async function ensureDaemonReady(opts = {}) {
  const forceWake = opts.forceWake !== false;
  if (_ensureInFlight) return _ensureInFlight;

  _ensureInFlight = (async () => {
    const settings = await getSettings();
    if (settings.token) {
      try {
        const ver = await api("/api/version", {}, settings);
        let downloadDir = "";
        try {
          const cfg = await api("/api/config", {}, settings);
          downloadDir = (cfg && cfg.data && cfg.data.download_dir) || "";
        } catch (_) {}
        return {
          ok: true,
          version: ver.version || "",
          daemonUrl: settings.daemonUrl,
          token: settings.token,
          downloadDir,
          viaNative: false,
        };
      } catch (_) {
        // Daemon is offline or token rotated; fall through to silent Native Messaging auto-wake.
      }
    }

    if (!forceWake) {
      return { ok: false, error: "OpenDL daemon is sleeping." };
    }

    try {
      const resp = await nativeCall({ cmd: "ensure_daemon", auto_start: true });
      if (resp && resp.ok && resp.daemon_url && resp.token) {
        const daemonUrl = normalizeDaemon(resp.daemon_url);
        const token = String(resp.token).trim();
        await EXT.storage.local.set({ daemonUrl, token });
        return {
          ok: true,
          version: resp.version || "",
          daemonUrl,
          token,
          downloadDir: resp.download_dir || "",
          viaNative: true,
        };
      }
      return {
        ok: false,
        error: (resp && resp.error) || "Could not start OpenDL automatically.",
      };
    } catch (err) {
      return {
        ok: false,
        error: (err && err.message) || "OpenDL background bridge not registered. Run `opendl setup` once.",
      };
    }
  })().finally(() => {
    _ensureInFlight = null;
  });

  return _ensureInFlight;
}

async function openSignedInDashboard() {
  try {
    const resp = await nativeCall({ cmd: "dashboard_url", auto_start: true });
    if (resp && resp.ok && resp.url) {
      const baseOrigin = normalizeDaemon(resp.daemon_url || resp.url);
      if (new URL(resp.url).origin === baseOrigin) {
        await EXT.tabs.create({ url: resp.url });
        return true;
      }
    }
  } catch (_) {}
  const settings = await getSettings();
  await EXT.tabs.create({ url: settings.daemonUrl + "/" });
  return false;
}

async function openDashboardToPair(daemonUrl) {
  const base = normalizeDaemon(daemonUrl || DEFAULT_DAEMON);
  const pairUrl = `${base}/?connect_ext=1`;
  if (EXT && EXT.tabs && EXT.tabs.query) {
    try {
      const tabs = await EXT.tabs.query({ url: [`${base}/*`] });
      if (Array.isArray(tabs) && tabs.length) {
        const target = tabs[0];
        await EXT.tabs.update(target.id, { active: true, url: pairUrl });
        if (target.windowId && EXT.windows && EXT.windows.update) {
          await EXT.windows.update(target.windowId, { focused: true }).catch(() => {});
        }
        return;
      }
    } catch (_) {}
  }
  await EXT.tabs.create({ url: pairUrl });
}

async function sendToOpenDL(rawUrl, overrides = {}) {
  const url = String(rawUrl || "").trim();
  if (!isSupportedDownloadUrl(url)) {
    throw new Error("Only http:// and https:// URLs can be sent to OpenDL.");
  }
  let settings = overrides.settings || await getSettings();
  if (!settings.token) {
    const ready = await ensureDaemonReady({ forceWake: true });
    if (!ready.ok) throw new Error(ready.error || "Could not connect to OpenDL.");
    settings = { ...settings, daemonUrl: ready.daemonUrl, token: ready.token };
  }

  const meta = {
    origin: "web",
    actor: "browser-extension",
  };
  if (settings.sendBrowserHeaders) {
    meta.browser_headers = true;
    const ref = sanitizeReferer(overrides.referer);
    if (ref) meta.referer = ref;
    const ua = sanitizeHeaderValue(
      overrides.userAgent || (typeof navigator !== "undefined" ? navigator.userAgent : ""),
      512
    );
    if (ua) meta.user_agent = ua;
  }
  const wantCookies = overrides.sendCookies !== undefined ? Boolean(overrides.sendCookies) : Boolean(settings.sendCookies);
  if (wantCookies) {
    const cookieHeader = sanitizeHeaderValue(
      overrides.cookie !== undefined ? overrides.cookie : await getCookiesForUrl(url),
      16384
    );
    if (cookieHeader) meta.cookie = cookieHeader;
  }
  const queue = String(overrides.queue || settings.queue || "default").trim() || "default";
  const destDir = String(
    overrides.destDir !== undefined ? overrides.destDir : settings.destDir
  ).trim();
  const payload = {
    url,
    queue,
    meta,
  };
  if (destDir) payload.dest_dir = destDir;
  if (overrides.filename && String(overrides.filename).trim()) {
    payload.filename = String(overrides.filename).trim();
  }
  if (overrides.paused) {
    payload.paused = true;
  }
  if (overrides.onDuplicate && String(overrides.onDuplicate).trim()) {
    payload.on_duplicate = String(overrides.onDuplicate).trim();
  }

  try {
    return await api(
      "/api/add",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      settings
    );
  } catch (_firstErr) {
    // Daemon may have been sleeping or its token rotated; auto-wake & re-sync once silently.
    const ready = await ensureDaemonReady({ forceWake: true });
    if (!ready.ok) throw _firstErr;
    const fresh = { ...settings, daemonUrl: ready.daemonUrl, token: ready.token };
    return api(
      "/api/add",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
      fresh
    );
  }
}
