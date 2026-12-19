const DEFAULT_DAEMON = "http://127.0.0.1:1700";
const EXT = globalThis.browser || globalThis.chrome;

function normalizeDaemon(value) {
  const url = new URL(value || DEFAULT_DAEMON);
  if (!["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) {
    throw new Error("For safety, the extension only connects to a loopback OpenDL daemon.");
  }
  if (!["http:", "https:"].includes(url.protocol)) throw new Error("Daemon URL must use http or https.");
  return url.origin;
}

async function getSettings() {
  const stored = await EXT.storage.local.get(["daemonUrl", "queue", "destDir", "token"]);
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
  return {
    daemonUrl: normalizeDaemon(stored.daemonUrl),
    queue: stored.queue || "default",
    destDir: stored.destDir || "",
    token
  };
}

async function api(path, options = {}, settingsOverride = null) {
  const settings = settingsOverride || await getSettings();
  if (!settings.token) throw new Error("Open OpenDL extension options and paste your daemon token first.");
  const daemonUrl = normalizeDaemon(settings.daemonUrl);
  const response = await fetch(daemonUrl + path, {
    ...options,
    headers: {
      "Authorization": `Bearer ${settings.token}`,
      "Content-Type": "application/json",
      "X-OpenDL-CSRF": "1",
      ...(options.headers || {})
    }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.ok === false) throw new Error(data.error || `OpenDL daemon returned HTTP ${response.status}`);
  return data;
}

async function sendToOpenDL(url, overrides = {}) {
  const settings = await getSettings();
  return api("/api/add", {
    method: "POST",
    body: JSON.stringify({
      url,
      queue: overrides.queue || settings.queue,
      dest_dir: overrides.destDir || settings.destDir || undefined
    })
  }, settings);
}
