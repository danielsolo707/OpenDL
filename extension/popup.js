const $ = (id) => document.getElementById(id);

let _activeHost = "";
let _autoIntercept = true;
let _ignoredDomains = "";

function setStatus(message, kind = "") {
  const el = $("status");
  el.textContent = message || "";
  el.className = kind ? `status ${kind}` : "status";
}

function setPill(text, kind = "") {
  $("connection").textContent = text;
  $("connectionPill").className = kind ? `pill ${kind}` : "pill";
}

function renderCatchMenu() {
  const catchBtn = $("toggleCatch");
  const paused = !_autoIntercept;
  catchBtn.className = paused ? "menu-item paused" : "menu-item";
  catchBtn.setAttribute("aria-pressed", String(paused));
  $("catchSub").textContent = paused
    ? "Paused — browser handles downloads"
    : "Active — catching new downloads";

  const siteBtn = $("toggleSite");
  if (!_activeHost) {
    siteBtn.disabled = true;
    siteBtn.className = "menu-item";
    $("siteSub").textContent = "Not available on this tab";
    return;
  }
  const excluded = isSiteExcluded(_activeHost, _ignoredDomains);
  siteBtn.disabled = false;
  siteBtn.className = excluded ? "menu-item active" : "menu-item";
  siteBtn.setAttribute("aria-pressed", String(excluded));
  $("siteSub").textContent = excluded
    ? `Ignored: ${_activeHost}`
    : _activeHost;
}

async function init() {
  const settings = await getSettings();
  _autoIntercept = settings.autoIntercept;
  _ignoredDomains = settings.ignoredDomains;

  const [tab] = await EXT.tabs.query({ active: true, currentWindow: true });
  if (tab?.url && isSupportedDownloadUrl(tab.url)) {
    _activeHost = extractHostname(tab.url);
  }
  renderCatchMenu();

  setPill("Connecting…");
  const ready = await ensureDaemonReady({ forceWake: true });
  if (!ready || !ready.ok) {
    setPill("Offline", "err");
    setStatus("Run `opendl setup` once to enable automatic background start.", "err");
    return;
  }

  setPill(ready.version ? `Ready · v${ready.version}` : "Ready", "ok");
  setStatus("");
}

$("toggleCatch").addEventListener("click", async () => {
  try {
    _autoIntercept = !_autoIntercept;
    await EXT.storage.local.set({ autoIntercept: _autoIntercept });
    renderCatchMenu();
    setStatus(_autoIntercept ? "Catching downloads from all sites." : "Paused catching downloads.", "ok");
  } catch (e) {
    setStatus(e.message, "err");
  }
});

$("toggleSite").addEventListener("click", async () => {
  if (!_activeHost) return;
  try {
    const res = toggleIgnoredDomain(_ignoredDomains, _activeHost);
    _ignoredDomains = res.list.join(", ");
    await EXT.storage.local.set({ ignoredDomains: _ignoredDomains });
    renderCatchMenu();
    setStatus(
      res.excluded
        ? `Won't catch downloads from ${_activeHost}.`
        : `Catching downloads from ${_activeHost} again.`,
      "ok"
    );
  } catch (e) {
    setStatus(e.message, "err");
  }
});

$("dashboard").addEventListener("click", async () => {
  setStatus("Opening Dashboard…");
  try {
    await openSignedInDashboard();
    window.close();
  } catch (e) {
    setStatus(e.message, "err");
  }
});

$("options").addEventListener("click", () => EXT.runtime.openOptionsPage());

$("help").addEventListener("click", () => {
  EXT.tabs.create({ url: "https://github.com/danielsolo707/OpenDL/wiki/Browser-Extension" });
});

init().catch((e) => {
  setPill("Error", "err");
  setStatus(e.message, "err");
});
