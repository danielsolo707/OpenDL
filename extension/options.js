const $ = (id) => document.getElementById(id);

function setStatus(message, kind = "") {
  const el = $("status");
  el.textContent = message || "";
  el.className = kind ? `status ${kind}` : "status";
}

function setConnPill(text, kind = "") {
  $("connText").textContent = text;
  $("connPill").className = kind ? `pill ${kind}` : "pill";
}

async function readFormSettings() {
  const minMB = Number($("minInterceptMB").value);
  return {
    daemonUrl: normalizeDaemon($("daemonUrl").value),
    token: $("token").value.trim(),
    queue: $("queue").value.trim() || "default",
    destDir: $("destDir").value.trim(),
    sendBrowserHeaders: Boolean($("sendBrowserHeaders").checked),
    sendCookies: Boolean($("sendCookies").checked),
    autoIntercept: Boolean($("autoIntercept").checked),
    confirmBeforeDownload: Boolean($("confirmBeforeDownload").checked),
    showNotifications: Boolean($("showNotifications").checked),
    minInterceptMB: Number.isFinite(minMB) && minMB > 0 ? minMB : 0,
    ignoredDomains: $("ignoredDomains").value.trim(),
  };
}

async function init() {
  const [s, cookiePerm] = await Promise.all([getSettings(), hasCookiePermission()]);
  $("daemonUrl").value = s.daemonUrl;
  $("token").value = s.token;
  $("queue").value = s.queue;
  $("destDir").value = s.destDir;
  $("sendBrowserHeaders").checked = s.sendBrowserHeaders;
  $("sendCookies").checked = Boolean(s.sendCookies && cookiePerm);
  $("autoIntercept").checked = s.autoIntercept;
  $("confirmBeforeDownload").checked = s.confirmBeforeDownload;
  $("showNotifications").checked = s.showNotifications;
  $("minInterceptMB").value = String(s.minInterceptMB || 0);
  $("ignoredDomains").value = s.ignoredDomains;

  const ready = await ensureDaemonReady({ forceWake: true });
  if (ready && ready.ok) {
    $("daemonUrl").value = ready.daemonUrl;
    $("token").value = ready.token;
    setConnPill(ready.version ? `Connected · v${ready.version}` : "Connected", "ok");
  } else {
    setConnPill("Run `opendl setup`", "err");
  }
}

$("sendCookies").addEventListener("change", async () => {
  const cb = $("sendCookies");
  if (!cb.checked) return;
  const granted = await requestCookiePermission();
  if (!granted) {
    cb.checked = false;
    setStatus("Cookie permission was not granted; site cookies remain disabled.", "err");
  } else {
    setStatus("Cookie permission granted. Click Save settings to keep it enabled.", "ok");
  }
});

$("toggleToken").addEventListener("click", () => {
  const input = $("token");
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  $("toggleToken").textContent = show ? "Hide" : "Show";
});

$("save").addEventListener("click", async () => {
  try {
    const s = await readFormSettings();
    if (s.sendCookies) {
      const okPerm = await hasCookiePermission();
      if (!okPerm) {
        const granted = await requestCookiePermission();
        if (!granted) {
          s.sendCookies = false;
          $("sendCookies").checked = false;
        }
      }
    }
    await EXT.storage.local.set({
      daemonUrl: s.daemonUrl,
      queue: s.queue,
      destDir: s.destDir,
      token: s.token,
      sendBrowserHeaders: s.sendBrowserHeaders,
      sendCookies: s.sendCookies,
      autoIntercept: s.autoIntercept,
      confirmBeforeDownload: s.confirmBeforeDownload,
      showNotifications: s.showNotifications,
      minInterceptMB: s.minInterceptMB,
      ignoredDomains: s.ignoredDomains,
    });
    try {
      if (EXT.storage.session) await EXT.storage.session.remove("token");
    } catch (_) {}
    setStatus("Settings saved.", "ok");
  } catch (e) {
    setStatus(e.message, "err");
  }
});

$("test").addEventListener("click", async () => {
  try {
    // Test the values currently typed in the form, even before pressing Save.
    const candidate = await readFormSettings();
    const v = await api("/api/version", {}, candidate);
    setConnPill(`Connected · v${v.version}`, "ok");
    setStatus(`Connected to OpenDL ${v.version}.`, "ok");
  } catch (e) {
    setConnPill("Failed", "err");
    setStatus(e.message, "err");
  }
});

$("openDashboard").addEventListener("click", async () => {
  try {
    await openSignedInDashboard();
  } catch (e) {
    setStatus(e.message, "err");
  }
});

init().catch((e) => setStatus(e.message, "err"));
