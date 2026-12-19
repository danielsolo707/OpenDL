const $ = (id) => document.getElementById(id);
async function init() {
  const settings = await getSettings();
  $("queue").value = settings.queue; $("destDir").value = settings.destDir;
  const [tab] = await EXT.tabs.query({active: true, currentWindow: true});
  if (tab?.url) $("url").value = tab.url;
  try { const v = await api("/api/version"); $("connection").textContent = `Connected to OpenDL ${v.version}`; }
  catch (e) { $("connection").textContent = `Not connected: ${e.message}`; }
}
$("send").addEventListener("click", async () => {
  $("status").textContent = "Sending…";
  try { await sendToOpenDL($("url").value.trim(), {queue: $("queue").value.trim(), destDir: $("destDir").value.trim()}); $("status").textContent = "Queued in OpenDL."; }
  catch (e) { $("status").textContent = e.message; }
});
$("options").addEventListener("click", () => EXT.runtime.openOptionsPage());
init().catch((e) => { $("connection").textContent = `Not connected: ${e.message}`; });
