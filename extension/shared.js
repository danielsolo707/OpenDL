const DEFAULT_DAEMON = "http://127.0.0.1:1700";
function normalizeDaemon(value) {
  const url = new URL(value || DEFAULT_DAEMON);
  if (!["127.0.0.1", "localhost", "[::1]"].includes(url.hostname)) {
    throw new Error("For safety, the extension only connects to a loopback OpenDL daemon.");
  }
  if (!["http:", "https:"].includes(url.protocol)) throw new Error("Daemon URL must use http or https.");
  return url.origin;
}
async function getSettings() {
  const stored = await chrome.storage.local.get(["daemonUrl", "queue", "destDir"]);
  const session = chrome.storage.session ? await chrome.storage.session.get(["token"]) : {};
  const local = await chrome.storage.local.get(["token"]);
  return {
    daemonUrl: normalizeDaemon(stored.daemonUrl),
    queue: stored.queue || "default",
    destDir: stored.destDir || "",
    token: session.token || local.token || ""
  };
}
async function api(path, options = {}) {
  const settings = await getSettings();
  if (!settings.token) throw new Error("Open OpenDL extension options and paste your daemon token first.");
  const response = await fetch(settings.daemonUrl + path, {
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
  });
}
