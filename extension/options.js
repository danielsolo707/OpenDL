const $ = (id) => document.getElementById(id);
async function init(){ const s=await getSettings(); $("daemonUrl").value=s.daemonUrl; $("queue").value=s.queue; $("destDir").value=s.destDir; }
$("save").addEventListener("click", async () => {
  try {
    const daemonUrl = normalizeDaemon($("daemonUrl").value);
    await chrome.storage.local.set({daemonUrl, queue:$("queue").value.trim()||"default", destDir:$("destDir").value.trim()});
    const token = $("token").value.trim();
    if (token) {
      if (chrome.storage.session) { await chrome.storage.session.set({token}); await chrome.storage.local.remove("token"); }
      else await chrome.storage.local.set({token});
    }
    $("status").textContent = "Saved.";
  } catch(e){ $("status").textContent=e.message; }
});
$("test").addEventListener("click", async()=>{ try{ const v=await api("/api/version"); $("status").textContent=`Connected to OpenDL ${v.version}.`; }catch(e){ $("status").textContent=e.message; }});
init();
