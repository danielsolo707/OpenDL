const $ = (id) => document.getElementById(id);

async function readFormSettings() {
  return {
    daemonUrl: normalizeDaemon($("daemonUrl").value),
    token: $("token").value.trim(),
    queue: $("queue").value.trim() || "default",
    destDir: $("destDir").value.trim()
  };
}

async function init() {
  const s = await getSettings();
  $("daemonUrl").value = s.daemonUrl;
  $("token").value = s.token;
  $("queue").value = s.queue;
  $("destDir").value = s.destDir;
}

$("save").addEventListener("click", async () => {
  try {
    const s = await readFormSettings();
    await EXT.storage.local.set({
      daemonUrl: s.daemonUrl,
      queue: s.queue,
      destDir: s.destDir,
      token: s.token
    });
    try {
      if (EXT.storage.session) await EXT.storage.session.remove("token");
    } catch (_) {}
    $("status").textContent = s.token ? "Saved. Token stored in this extension's browser storage." : "Saved without a token.";
  } catch (e) {
    $("status").textContent = e.message;
  }
});

$("test").addEventListener("click", async () => {
  try {
    // Test the values currently typed in the form, even before pressing Save.
    const candidate = await readFormSettings();
    const v = await api("/api/version", {}, candidate);
    $("status").textContent = `Connected to OpenDL ${v.version}.`;
  } catch (e) {
    $("status").textContent = e.message;
  }
});

init().catch((e) => { $("status").textContent = e.message; });
