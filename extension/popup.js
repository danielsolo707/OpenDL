const $ = (id) => document.getElementById(id);

let _daemonUrl = DEFAULT_DAEMON;
let _activeTabUrl = "";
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

function populateQueues(queues, selected) {
  const select = $("queue");
  const names = new Set(["default"]);
  if (selected) names.add(selected);
  if (Array.isArray(queues)) {
    for (const q of queues) {
      if (q && q.name) names.add(String(q.name));
    }
  }
  select.textContent = "";
  for (const name of names) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    if (name === selected) opt.selected = true;
    select.appendChild(opt);
  }
}

function renderRecent(jobs) {
  const card = $("recentCard");
  const list = $("recentList");
  list.textContent = "";
  if (!Array.isArray(jobs) || !jobs.length) {
    card.hidden = true;
    return;
  }
  const activeStatuses = new Set(["downloading", "queued", "paused", "probing"]);
  const sorted = [...jobs].sort((a, b) => {
    const aAct = activeStatuses.has(a.status) ? 0 : 1;
    const bAct = activeStatuses.has(b.status) ? 0 : 1;
    if (aAct !== bAct) return aAct - bAct;
    const aTs = Number(a.finished || a.started || a.created || 0);
    const bTs = Number(b.finished || b.started || b.created || 0);
    return bTs - aTs;
  });
  for (const job of sorted.slice(0, 4)) {
    const item = document.createElement("div");
    item.className = "job-item";

    const top = document.createElement("div");
    top.className = "job-top";

    const name = document.createElement("div");
    name.className = "job-name";
    name.textContent = job.filename || job.url || job.id || "download";

    const total = Number(job.total || 0);
    const done = Number(job.downloaded || 0);
    const pct = Number.isFinite(Number(job.progress))
      ? Math.max(0, Math.min(100, Math.round(Number(job.progress))))
      : (total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : (job.status === "completed" ? 100 : 0));

    const meta = document.createElement("div");
    meta.className = "job-meta";
    meta.textContent = job.status === "completed"
      ? "done"
      : job.status === "failed"
      ? "failed"
      : total > 0
      ? `${pct}% · ${formatBytes(done)}`
      : String(job.status || "");

    top.appendChild(name);
    top.appendChild(meta);
    item.appendChild(top);

    const bar = document.createElement("div");
    bar.className = job.status === "completed" ? "bar done" : job.status === "failed" ? "bar err" : "bar";
    const fill = document.createElement("span");
    fill.style.width = `${pct}%`;
    bar.appendChild(fill);
    item.appendChild(bar);

    list.appendChild(item);
  }
  card.hidden = false;
}

async function init() {
  const settings = await getSettings();
  _daemonUrl = settings.daemonUrl;
  _autoIntercept = settings.autoIntercept;
  _ignoredDomains = settings.ignoredDomains;
  populateQueues([], settings.queue);
  $("destDir").value = settings.destDir;

  const [tab] = await EXT.tabs.query({ active: true, currentWindow: true });
  if (tab?.url && isSupportedDownloadUrl(tab.url)) {
    _activeTabUrl = tab.url;
    _activeHost = extractHostname(tab.url);
    $("url").value = tab.url;
  }
  renderCatchMenu();

  if (!settings.token) {
    setPill("Token needed", "err");
    setStatus("Click Options and paste the token from `opendl token`.", "err");
    return;
  }

  try {
    const [ver, queuesRes, snapRes] = await Promise.all([
      api("/api/version", {}, settings),
      api("/api/queues", {}, settings).catch(() => ({ data: [] })),
      api("/api/snapshot", {}, settings).catch(() => ({ data: { jobs: [] } })),
    ]);
    setPill(`v${ver.version}`, "ok");
    populateQueues(queuesRes.data || [], settings.queue);
    renderRecent(snapRes.data?.jobs || []);
  } catch (e) {
    setPill("Offline", "err");
    setStatus(e.message, "err");
  }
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

$("send").addEventListener("click", async () => {
  const url = $("url").value.trim();
  if (!isSupportedDownloadUrl(url)) {
    setStatus("Enter a valid http:// or https:// URL.", "err");
    return;
  }
  setStatus("Sending…");
  try {
    const referer = _activeTabUrl && _activeTabUrl !== url ? _activeTabUrl : "";
    await sendToOpenDL(url, {
      queue: $("queue").value.trim(),
      destDir: $("destDir").value.trim(),
      referer,
    });
    setStatus("Queued in OpenDL.", "ok");
    const snap = await api("/api/snapshot").catch(() => null);
    if (snap?.data?.jobs) renderRecent(snap.data.jobs);
  } catch (e) {
    setStatus(e.message, "err");
  }
});

$("dashboard").addEventListener("click", () => {
  EXT.tabs.create({ url: _daemonUrl + "/" });
});

$("options").addEventListener("click", () => EXT.runtime.openOptionsPage());

$("help").addEventListener("click", () => {
  EXT.tabs.create({ url: "https://github.com/danielsolo707/OpenDL/blob/main/extension/README.md" });
});

init().catch((e) => {
  setPill("Error", "err");
  setStatus(e.message, "err");
});
