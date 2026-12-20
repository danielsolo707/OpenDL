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
    autoIntercept: Boolean($("autoIntercept").checked),
    minInterceptMB: Number.isFinite(minMB) && minMB > 0 ? minMB : 0,
    ignoredDomains: $("ignoredDomains").value.trim(),
  };
}

async function init() {
  const s = await getSettings();
  $("daemonUrl").value = s.daemonUrl;
  $("token").value = s.token;
  $("queue").value = s.queue;
  $("destDir").value = s.destDir;
  $("sendBrowserHeaders").checked = s.sendBrowserHeaders;
  $("autoIntercept").checked = s.autoIntercept;
  $("minInterceptMB").value = String(s.minInterceptMB || 0);
  $("ignoredDomains").value = s.ignoredDomains;
}

$("toggleToken").addEventListener("click", () => {
  const input = $("token");
  const show = input.type === "password";
  input.type = show ? "text" : "password";
  $("toggleToken").textContent = show ? "Hide" : "Show";
});

$("save").addEventListener("click", async () => {
  try {
    const s = await readFormSettings();
    await EXT.storage.local.set({
      daemonUrl: s.daemonUrl,
      queue: s.queue,
      destDir: s.destDir,
      token: s.token,
      sendBrowserHeaders: s.sendBrowserHeaders,
      autoIntercept: s.autoIntercept,
      minInterceptMB: s.minInterceptMB,
      ignoredDomains: s.ignoredDomains,
    });
    try {
      if (EXT.storage.session) await EXT.storage.session.remove("token");
    } catch (_) {}
    setStatus(
      s.token
        ? "Saved. Token stored in this extension's local browser storage."
        : "Saved without a token.",
      "ok"
    );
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

$("openDashboard").addEventListener("click", () => {
  try {
    const url = normalizeDaemon($("daemonUrl").value);
    EXT.tabs.create({ url: url + "/" });
  } catch (e) {
    setStatus(e.message, "err");
  }
});

init().catch((e) => setStatus(e.message, "err"));
