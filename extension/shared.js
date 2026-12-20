const DEFAULT_DAEMON = "http://127.0.0.1:1700";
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

async function getSettings() {
  const stored = await EXT.storage.local.get([
    "daemonUrl",
    "queue",
    "destDir",
    "token",
    "sendBrowserHeaders",
    "autoIntercept",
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
    // Catch downloads by default (FDM-style); only paused when explicitly set to false.
    autoIntercept: stored.autoIntercept !== false,
    minInterceptMB: Number.isFinite(minMB) && minMB > 0 ? minMB : 0,
    ignoredDomains: String(stored.ignoredDomains || ""),
  };
}

async function api(path, options = {}, settingsOverride = null) {
  const settings = settingsOverride || await getSettings();
  if (!settings.token) {
    throw new Error("Open OpenDL extension Options and paste your daemon token first.");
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
    throw new Error("Token rejected (401). Run `opendl token` and update Options.");
  }
  if (!response.ok || data.ok === false) {
    throw new Error(data.error || `OpenDL daemon returned HTTP ${response.status}`);
  }
  return data;
}

async function sendToOpenDL(rawUrl, overrides = {}) {
  const url = String(rawUrl || "").trim();
  if (!isSupportedDownloadUrl(url)) {
    throw new Error("Only http:// and https:// URLs can be sent to OpenDL.");
  }
  const settings = overrides.settings || await getSettings();
  const meta = {
    origin: "web",
    actor: "browser-extension",
  };
  if (settings.sendBrowserHeaders) {
    meta.browser_headers = true;
    const ref = sanitizeReferer(overrides.referer);
    if (ref) meta.referer = ref;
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
  return api(
    "/api/add",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    settings
  );
}
