"""Interactive web dashboard for OpenDL daemon (zero extra deps). Served at `GET /`."""
from __future__ import annotations

DASHBOARD_HTML = """<!doctype html>
<html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OpenDL Dashboard</title>
<style>
 :root{--bg:#0d101d;--bg2:#131729;--card:#181d33;--card2:#1e2440;--border:#272e4f;--fg:#edf0f8;--dim:#939db8;--accent:#7c5cff;--accent2:#38d6ff;--green:#3ecf8e;--red:#ff5d6c;--yellow:#ffcc66;--magenta:#c77dff;--shadow:0 10px 30px rgba(0,0,0,.35)}
 [data-theme="light"]{--bg:#f3f5fa;--bg2:#ffffff;--card:#ffffff;--card2:#f0f3fa;--border:#dce1ee;--fg:#181d2c;--dim:#5d6782;--accent:#5f3df5;--accent2:#0284c7;--green:#059669;--red:#dc2626;--yellow:#d97706;--magenta:#9333ea;--shadow:0 8px 24px rgba(15,23,42,.08)}
 *{box-sizing:border-box}
 body{margin:0;background:radial-gradient(900px 480px at 85% -10%,rgba(124,92,255,.18),transparent),var(--bg);color:var(--fg);font:14px/1.5 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,Helvetica,Arial}
 header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between;padding:14px 22px;border-bottom:1px solid var(--border);position:sticky;top:0;z-index:20;background:color-mix(in srgb,var(--bg) 85%,transparent);backdrop-filter:blur(10px)}
 .brand{display:flex;align-items:center;gap:10px}
 h1{font-size:20px;margin:0;font-weight:800;letter-spacing:.2px}h1 span{color:var(--accent)}
 .sub{color:var(--dim);font-size:12px}
 .hdr-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
 .pill{display:inline-flex;align-items:center;gap:6px;background:var(--card);border:1px solid var(--border);border-radius:999px;padding:5px 11px;color:var(--dim);font-size:12px}
 .dot{width:8px;height:8px;border-radius:50%;background:var(--green)}.dot.off{background:var(--red)}
 .wrap{max-width:1200px;margin:20px auto;padding:0 16px}
 .alert{display:none;margin-bottom:14px;padding:11px 14px;border-radius:12px;border:1px solid var(--red);background:color-mix(in srgb,var(--red) 12%,transparent);color:var(--fg);align-items:center;justify-content:space-between;gap:10px}
 .alert.show{display:flex}
 .stats{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin-bottom:14px}
 .stat{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:12px 14px;box-shadow:var(--shadow)}
 .stat b{display:block;font-size:20px;line-height:1.2}.stat small{color:var(--dim);text-transform:uppercase;letter-spacing:.07em;font-size:10px}
 .spark-card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:10px 14px;margin-bottom:14px;display:flex;align-items:center;justify-content:space-between;gap:12px}
 .spark-card svg{flex:1;height:36px;max-width:680px}
 .card{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:14px;box-shadow:var(--shadow);margin-bottom:14px}
 .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
 input,select{background:var(--bg2);border:1px solid var(--border);color:var(--fg);border-radius:10px;padding:9px 11px;font:inherit}
 input.grow{flex:1;min-width:220px}
 button{background:var(--accent);border:1px solid transparent;color:#fff;border-radius:10px;padding:8px 13px;font:inherit;font-weight:600;cursor:pointer;transition:opacity .15s,transform .08s}
 button:hover{opacity:.92}button:active{transform:scale(.98)}
 button.ghost{background:var(--card2);color:var(--fg);border-color:var(--border);padding:6px 10px;font-size:12px}
 button.danger{background:color-mix(in srgb,var(--red) 18%,transparent);color:var(--red);border-color:color-mix(in srgb,var(--red) 45%,transparent);padding:6px 10px;font-size:12px}
 .adv{display:none;margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px}
 .adv.open{display:grid}
 .tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px;align-items:center;justify-content:space-between}
 .tab-group{display:flex;gap:6px;flex-wrap:wrap}
 .tab{background:var(--card);border:1px solid var(--border);color:var(--dim);padding:6px 12px;border-radius:999px;font-size:12px;cursor:pointer}
 .tab.on{background:var(--accent);color:#fff;border-color:var(--accent)}
 .table-wrap{background:var(--card);border:1px solid var(--border);border-radius:14px;overflow-x:auto;box-shadow:var(--shadow)}
 table{width:100%;border-collapse:collapse;min-width:760px}
 th,td{padding:10px 12px;text-align:left;border-bottom:1px solid var(--border);vertical-align:middle}
 th{color:var(--dim);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.07em;background:var(--bg2)}
 tr:hover td{background:var(--card2)}
 .bar{height:8px;border-radius:6px;background:var(--border);overflow:hidden;min-width:110px}
 .bar>i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--accent2));transition:width .3s}
 .st{font-size:11px;font-weight:600;padding:2px 8px;border-radius:999px;border:1px solid var(--border);display:inline-block}
 .active{color:var(--accent2)}.completed{color:var(--green)}.failed{color:var(--red)}.paused{color:var(--magenta)}.queued{color:var(--yellow)}.canceled{color:var(--dim)}
 .cat{font-size:11px;color:var(--dim);background:var(--bg2);border:1px solid var(--border);padding:1px 7px;border-radius:6px;margin-left:6px}
 .name{max-width:290px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer;font-weight:600}
 .err-line{font-size:11px;color:var(--red);margin-top:2px;max-width:290px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
 .dim{color:var(--dim)}.empty{padding:26px;text-align:center;color:var(--dim)}
 .modal-bg{display:none;position:fixed;inset:0;background:rgba(0,0,0,.6);z-index:50;align-items:center;justify-content:center;padding:16px}
 .modal-bg.open{display:flex}
 .modal{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:18px;max-width:520px;width:100%;box-shadow:var(--shadow)}
 .modal h3{margin:0 0 10px}.kv{display:grid;grid-template-columns:110px 1fr;gap:6px 10px;font-size:13px;word-break:break-all}
 .toast{position:fixed;right:18px;bottom:18px;background:var(--card2);border:1px solid var(--accent);color:var(--fg);padding:10px 14px;border-radius:10px;box-shadow:var(--shadow);display:none;z-index:60}
 @media(max-width:900px){.stats{grid-template-columns:repeat(3,minmax(0,1fr))}}
 @media(max-width:540px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style></head><body>
<header>
 <div class="brand"><h1>Open<span>DL</span></h1><span class="sub">unified download manager · humans + agents</span></div>
 <div class="hdr-right">
  <span class="pill"><i class="dot" id="connDot"></i><span id="connTxt">connecting…</span></span>
  <span class="pill">conc=<b id="concVal">-</b> <button class="ghost" id="concDec" title="Decrease concurrency">-</button><button class="ghost" id="concInc" title="Increase concurrency">+</button></span>
  <button class="ghost" id="themeBtn" title="Toggle theme">Theme</button>
  <button class="ghost" id="authBtn" title="Set API token">Token</button>
 </div>
</header>

<div class="wrap">
 <div class="alert" id="errBanner"><span id="errText"></span><button class="ghost" id="openAuthBtn">Enter Token</button></div>

 <div class="stats" id="stats"></div>

 <div class="spark-card">
  <div><small class="dim">LIVE THROUGHPUT (60s)</small><div id="liveSpeed" style="font-weight:700">0 B/s</div></div>
  <svg id="spark" viewBox="0 0 300 36" preserveAspectRatio="none"><polyline fill="none" stroke="var(--accent2)" stroke-width="2" points="0,35 300,35"/></svg>
 </div>

 <div class="card">
  <form id="addf">
   <div class="row">
    <input id="url" class="grow" placeholder="https://example.com/file.zip  (or magnet:…)" autocomplete="off">
    <button type="button" class="ghost" id="advBtn">Options</button>
    <button type="submit">Add Download</button>
   </div>
   <div class="adv" id="advBox">
    <input id="optQueue" placeholder="Queue (default)">
    <input id="optConn" type="number" min="1" max="32" placeholder="Connections (4)">
    <input id="optLimit" type="number" min="0" placeholder="Speed limit B/s (0)">
    <select id="optBackend"><option value="">backend: auto</option><option value="http">http</option><option value="aria2">aria2</option><option value="ytdlp">ytdlp</option><option value="qbittorrent">qbittorrent</option></select>
    <input id="optChecksum" placeholder="Checksum (optional)">
    <select id="optCsumType"><option value="sha256">sha256</option><option value="sha1">sha1</option><option value="md5">md5</option><option value="sha512">sha512</option></select>
    <input id="optOut" placeholder="Output subfolder/dir">
    <label class="row" style="font-size:12px;color:var(--dim)"><input type="checkbox" id="optExtract"> Extract archive</label>
   </div>
  </form>
 </div>

 <div class="tabs">
  <div class="tab-group" id="viewTabs">
   <button class="tab on" data-view="downloads">Downloads</button>
   <button class="tab" data-view="queues">Queues</button>
   <button class="tab" data-view="schedules">Schedules</button>
   <button class="tab" data-view="events">Events</button>
  </div>
  <div class="row" id="dlToolbar">
   <input id="searchBox" placeholder="Filter filename/url…" style="padding:6px 10px;min-width:170px">
   <select id="statusFilter" style="padding:6px 10px">
    <option value="">All statuses</option><option value="active">Active</option><option value="queued">Queued</option>
    <option value="paused">Paused</option><option value="completed">Completed</option><option value="failed">Failed</option><option value="canceled">Canceled</option>
   </select>
   <button class="ghost" id="pauseAllBtn">Pause All</button>
   <button class="ghost" id="resumeAllBtn">Resume All</button>
   <button class="danger" id="cancelAllBtn">Cancel All</button>
  </div>
 </div>

 <div id="viewDownloads">
  <div class="table-wrap">
   <table><thead><tr><th>File</th><th>Status</th><th>Progress</th><th>Speed</th><th>Size</th><th>ETA</th><th>Actions</th></tr></thead>
   <tbody id="rows"><tr><td colspan="7" class="empty">no downloads yet</td></tr></tbody></table>
  </div>
 </div>

 <div id="viewQueues" style="display:none">
  <div class="card">
   <form id="qForm" class="row">
    <input id="qName" placeholder="Queue name" required>
    <input id="qConc" type="number" min="1" value="4" placeholder="Concurrency">
    <input id="qLim" type="number" min="0" value="0" placeholder="Speed limit B/s">
    <button type="submit">Save Queue</button>
   </form>
  </div>
  <div class="table-wrap"><table><thead><tr><th>Queue</th><th>Concurrency</th><th>Speed Limit</th><th>Default Dir</th></tr></thead><tbody id="qRows"></tbody></table></div>
 </div>

 <div id="viewSchedules" style="display:none">
  <div class="card">
   <form id="sForm" class="row">
    <select id="sKind"><option value="daily">daily</option><option value="at">at</option><option value="weekly">weekly</option><option value="interval">interval</option></select>
    <input id="sAt" placeholder="At (HH:MM or ISO)">
    <input id="sInt" type="number" min="0" placeholder="Interval sec">
    <input id="sUrl" class="grow" placeholder="URL (optional; blank resumes target)">
    <input id="sTarget" value="default" placeholder="Target queue/id">
    <button type="submit">Add Schedule</button>
   </form>
  </div>
  <div class="table-wrap"><table><thead><tr><th>ID</th><th>Kind</th><th>At/Int</th><th>Target/URL</th><th>TZ</th><th>Action</th></tr></thead><tbody id="sRows"></tbody></table></div>
 </div>

 <div id="viewEvents" style="display:none">
  <div class="table-wrap"><table><thead><tr><th>Time</th><th>Type</th><th>Job</th><th>Queue</th><th>Data</th></tr></thead><tbody id="eRows"></tbody></table></div>
 </div>
</div>

<div class="modal-bg" id="authModal">
 <div class="modal">
  <h3>Daemon Token Required</h3>
  <p class="dim">Paste the token from your <code>opendl.token</code> file or CLI output.</p>
  <form id="tokenForm" class="row"><input id="tokenInput" class="grow" type="password" placeholder="Bearer token"><button type="submit">Save</button><button type="button" class="ghost" id="closeAuth">Cancel</button></form>
 </div>
</div>

<div class="modal-bg" id="detailModal">
 <div class="modal">
  <div class="row" style="justify-content:space-between;margin-bottom:10px"><h3 style="margin:0">Job Details</h3><button class="ghost" id="closeDetail">Close</button></div>
  <div class="kv" id="detailBody"></div>
 </div>
</div>

<div class="toast" id="toast"></div>

<script>
const qsTok = new URLSearchParams(location.search).get('token');
if (qsTok) {
  localStorage.setItem('opendl_token', qsTok);
  try {
    const u = new URL(location.href);
    u.searchParams.delete('token');
    history.replaceState(null, '', u.pathname + u.search + u.hash);
  } catch (e) {}
}
let TOKEN = qsTok || localStorage.getItem('opendl_token') || '';
let curView = 'downloads';
let speedHist = new Array(60).fill(0);
let lastJobs = [];
let curConc = 4;

const savedTheme = localStorage.getItem('opendl_theme') || 'dark';
document.documentElement.setAttribute('data-theme', savedTheme);

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const human = n => {n=+n||0;const u=['B','K','M','G','T'];let i=0;while(n>=1024&&i<u.length-1){n/=1024;i++}return (i===0&&n===Math.floor(n)?n:n.toFixed(1))+u[i]};
const fmtEta = j => {if(j.status!=='active'||!j.total||!j.speed||j.speed<=0)return '-';let s=Math.floor((j.total-j.downloaded)/j.speed);if(s<60)return s+'s';let m=Math.floor(s/60);s%=60;if(m<60)return m+'m'+String(s).padStart(2,'0')+'s';let h=Math.floor(m/60);m%=60;return h+'h'+String(m).padStart(2,'0')+'m'};
function toast(m){const t=document.getElementById('toast');t.textContent=m;t.style.display='block';clearTimeout(window._tt);window._tt=setTimeout(()=>t.style.display='none',2800)}

async function api(p, d) {
  const headers = {'Content-Type':'application/json'};
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  const r = await fetch(p, {method: d ? 'POST' : 'GET', headers, body: d ? JSON.stringify(d) : undefined});
  const data = await r.json().catch(()=>({ok:false,error:'HTTP '+r.status}));
  if (r.status === 401) {
    const err = new Error('Unauthorized (invalid or missing token)');
    err.code = 401;
    throw err;
  }
  if (!r.ok && !data.error) data.error = 'HTTP ' + r.status;
  return data;
}

function drawSpark() {
  const mx = Math.max(1024, ...speedHist);
  const pts = speedHist.map((v, i) => `${(i / (speedHist.length - 1)) * 300},${34 - (v / mx) * 30}`).join(' ');
  document.querySelector('#spark polyline').setAttribute('points', pts);
}

function showError(msg, isAuth=false) {
  const b = document.getElementById('errBanner');
  document.getElementById('errText').textContent = msg;
  document.getElementById('openAuthBtn').style.display = isAuth ? 'inline-block' : 'none';
  b.classList.add('show');
  document.getElementById('connDot').classList.add('off');
  document.getElementById('connTxt').textContent = isAuth ? 'auth required' : 'offline';
}
function clearError() {
  document.getElementById('errBanner').classList.remove('show');
  document.getElementById('connDot').classList.remove('off');
  document.getElementById('connTxt').textContent = 'connected';
}

async function jobOp(kind, id) {
  try {
    if (kind === 'rm') {
      const purge = confirm('Delete downloaded file from disk too?\\nOK = delete record AND file (purge)\\nCancel = delete record only');
      await api('/api/rm', {id, purge});
    } else if (kind === 'limit') {
      const v = prompt('Speed limit in bytes/sec (0 = unlimited):', '0');
      if (v === null) return;
      await api('/api/limit', {id, bytes_per_sec: parseInt(v, 10) || 0});
    } else {
      const map = {pause:'/api/pause', resume:'/api/resume', cancel:'/api/cancel', refresh:'/api/refresh'};
      await api(map[kind], {id});
    }
    refresh();
  } catch (e) { toast(e.message); }
}

function openDetails(id) {
  const j = lastJobs.find(x => x.id === id);
  if (!j) return;
  const rows = [
    ['ID', j.id], ['Filename', j.filename || '-'], ['Status', j.status],
    ['URL', j.url], ['Dest', j.dest || '-'], ['Queue', j.queue],
    ['Backend', j.backend + ' (' + j.protocol + ')'], ['Category', j.category || '-'],
    ['Progress', `${human(j.downloaded)} / ${j.total ? human(j.total) : '?'} (${(j.progress||0).toFixed(1)}%)`],
    ['Speed Limit', j.speed_limit ? human(j.speed_limit) + '/s' : 'unlimited'],
    ['Checksum', j.checksum ? `${j.checksum_type}: ${j.checksum}` : '-'],
    ['Error', j.error || '-'],
  ];
  document.getElementById('detailBody').innerHTML = rows.map(([k, v]) => `<div class="dim">${esc(k)}</div><div>${esc(v)}</div>`).join('');
  document.getElementById('detailModal').classList.add('open');
}

async function refresh() {
  try {
    const [ls, st] = await Promise.all([api('/api/ls'), api('/api/status')]);
    clearError();
    const s = st.data || {};
    curConc = s.max_concurrent ?? curConc;
    document.getElementById('concVal').textContent = curConc;
    const spd = s.downloading_bytes_per_sec ?? 0;
    speedHist.push(spd); if (speedHist.length > 60) speedHist.shift();
    drawSpark();
    document.getElementById('liveSpeed').textContent = human(spd) + '/s';
    document.getElementById('stats').innerHTML =
      `<div class="stat"><b>${esc(s.total??0)}</b><small>Total</small></div>`+
      `<div class="stat"><b style="color:var(--accent2)">${esc(s.active??0)}</b><small>Active</small></div>`+
      `<div class="stat"><b style="color:var(--yellow)">${esc(s.queued??0)}</b><small>Queued</small></div>`+
      `<div class="stat"><b style="color:var(--magenta)">${esc(s.paused??0)}</b><small>Paused</small></div>`+
      `<div class="stat"><b style="color:var(--green)">${esc(s.completed??0)}</b><small>Done</small></div>`+
      `<div class="stat"><b style="color:var(--red)">${esc(s.failed??0)}</b><small>Failed</small></div>`;

    lastJobs = (ls.data || []).slice().sort((a, b) => (b.created||0) - (a.created||0));
    const q = document.getElementById('searchBox').value.trim().toLowerCase();
    const sf = document.getElementById('statusFilter').value;
    const jobs = lastJobs.filter(j => (!sf || j.status === sf) && (!q || (j.filename||'').toLowerCase().includes(q) || (j.url||'').toLowerCase().includes(q) || j.id.includes(q)));
    const tb = document.getElementById('rows');
    if (!jobs.length) {
      tb.innerHTML = '<tr><td colspan="7" class="empty">no matching downloads</td></tr>';
    } else {
      tb.innerHTML = jobs.map(j => {
        const cat = j.category ? `<span class="cat">${esc(j.category)}</span>` : '';
        const err = j.error ? `<div class="err-line" title="${esc(j.error)}">${esc(j.error)}</div>` : '';
        const retryBtn = (j.status === 'failed' || j.status === 'canceled') ? `<button class="ghost" data-op="refresh" data-id="${esc(j.id)}" title="Retry">↻</button> ` : '';
        return `<tr>
          <td><div class="name" data-detail="${esc(j.id)}" title="${esc(j.url)}">${esc(j.filename || j.url)}${cat}</div>${err}</td>
          <td><span class="st ${esc(j.status)}">${esc(j.status)}</span></td>
          <td><div class="bar"><i style="width:${Math.min(100, j.progress||0)}%"></i></div><span class="dim" style="font-size:12px">${(j.progress||0).toFixed(1)}%</span></td>
          <td>${j.speed ? esc(human(j.speed)) + '/s' : '-'}</td>
          <td>${j.total ? esc(human(j.total)) : '-'}</td>
          <td class="dim">${esc(fmtEta(j))}</td>
          <td style="white-space:nowrap">
            <button class="ghost" data-op="pause" data-id="${esc(j.id)}" title="Pause">⏸</button>
            <button class="ghost" data-op="resume" data-id="${esc(j.id)}" title="Resume">▶</button>
            ${retryBtn}<button class="ghost" data-op="limit" data-id="${esc(j.id)}" title="Speed Limit">⚡</button>
            <button class="ghost" data-op="cancel" data-id="${esc(j.id)}" title="Cancel">⏹</button>
            <button class="danger" data-op="rm" data-id="${esc(j.id)}" title="Remove">🗑</button>
          </td>
        </tr>`;
      }).join('');
    }
    if (curView === 'queues') await refreshQueues();
    else if (curView === 'schedules') await refreshSchedules();
    else if (curView === 'events') await refreshEvents();
  } catch (e) {
    showError(e.message || 'Cannot reach OpenDL daemon', e.code === 401);
  }
}

async function refreshQueues() {
  const r = await api('/api/queues');
  const qs = r.data || [];
  document.getElementById('qRows').innerHTML = qs.map(q =>
    `<tr><td><b>${esc(q.name)}</b></td><td>${esc(q.concurrency)}</td><td>${q.speed_limit?esc(human(q.speed_limit))+'/s':'unlimited'}</td><td class="dim">${esc(q.default_dir||'-')}</td></tr>`
  ).join('') || '<tr><td colspan="4" class="empty">no queues</td></tr>';
}

async function refreshSchedules() {
  const r = await api('/api/schedules');
  const ss = r.data || [];
  document.getElementById('sRows').innerHTML = ss.map(s =>
    `<tr><td class="dim">${esc(s.id)}</td><td>${esc(s.kind)}</td><td>${esc(s.at || (s.interval_seconds?s.interval_seconds+'s':'-'))}</td><td>${esc(s.url||s.target)}</td><td>${esc(s.tz)}</td><td><button class="danger" data-srm="${esc(s.id)}">Remove</button></td></tr>`
  ).join('') || '<tr><td colspan="6" class="empty">no schedules</td></tr>';
}

async function refreshEvents() {
  const r = await api('/api/events?limit=50');
  const ev = r.data || [];
  document.getElementById('eRows').innerHTML = ev.map(e => {
    const t = e.time ? new Date(e.time * 1000).toLocaleString() : '-';
    return `<tr><td class="dim">${esc(t)}</td><td><b>${esc(e.type)}</b></td><td class="dim">${esc(e.job_id||'-')}</td><td>${esc(e.queue||'-')}</td><td class="dim">${esc(e.data||'')}</td></tr>`;
  }).join('') || '<tr><td colspan="5" class="empty">no events</td></tr>';
}

document.getElementById('rows').addEventListener('click', e => {
  const btn = e.target.closest('button[data-op]');
  if (btn) { jobOp(btn.dataset.op, btn.dataset.id); return; }
  const nm = e.target.closest('[data-detail]');
  if (nm) openDetails(nm.dataset.detail);
});
document.getElementById('sRows').addEventListener('click', async e => {
  const b = e.target.closest('button[data-srm]');
  if (!b) return;
  await api('/api/schedule_rm', {id: b.dataset.srm});
  refreshSchedules();
});

document.getElementById('viewTabs').addEventListener('click', e => {
  const b = e.target.closest('button[data-view]');
  if (!b) return;
  curView = b.dataset.view;
  document.querySelectorAll('#viewTabs .tab').forEach(x => x.classList.toggle('on', x === b));
  ['downloads','queues','schedules','events'].forEach(v => {
    document.getElementById('view' + v[0].toUpperCase() + v.slice(1)).style.display = (v === curView) ? '' : 'none';
  });
  document.getElementById('dlToolbar').style.display = curView === 'downloads' ? 'flex' : 'none';
  refresh();
});

document.getElementById('advBtn').addEventListener('click', () => document.getElementById('advBox').classList.toggle('open'));
document.getElementById('themeBtn').addEventListener('click', () => {
  const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', cur);
  localStorage.setItem('opendl_theme', cur);
});
document.getElementById('authBtn').addEventListener('click', () => document.getElementById('authModal').classList.add('open'));
document.getElementById('openAuthBtn').addEventListener('click', () => document.getElementById('authModal').classList.add('open'));
document.getElementById('closeAuth').addEventListener('click', () => document.getElementById('authModal').classList.remove('open'));
document.getElementById('closeDetail').addEventListener('click', () => document.getElementById('detailModal').classList.remove('open'));
document.getElementById('tokenForm').addEventListener('submit', e => {
  e.preventDefault();
  TOKEN = document.getElementById('tokenInput').value.trim();
  localStorage.setItem('opendl_token', TOKEN);
  document.getElementById('authModal').classList.remove('open');
  refresh();
});

document.getElementById('concInc').addEventListener('click', async () => { await api('/api/concurrency', {value: curConc + 1}); refresh(); });
document.getElementById('concDec').addEventListener('click', async () => { await api('/api/concurrency', {value: Math.max(1, curConc - 1)}); refresh(); });
document.getElementById('pauseAllBtn').addEventListener('click', async () => { await api('/api/pause_all', {}); refresh(); });
document.getElementById('resumeAllBtn').addEventListener('click', async () => { await api('/api/resume_all', {}); refresh(); });
document.getElementById('cancelAllBtn').addEventListener('click', async () => { if (confirm('Cancel all active/queued/paused jobs?')) { await api('/api/cancel_all', {}); refresh(); } });
document.getElementById('searchBox').addEventListener('input', refresh);
document.getElementById('statusFilter').addEventListener('change', refresh);

document.getElementById('addf').addEventListener('submit', async e => {
  e.preventDefault();
  const u = document.getElementById('url').value.trim();
  if (!u) return;
  const payload = {url: u};
  const q = document.getElementById('optQueue').value.trim(); if (q) payload.queue = q;
  const c = parseInt(document.getElementById('optConn').value, 10); if (c > 0) payload.connections = c;
  const sl = parseInt(document.getElementById('optLimit').value, 10); if (sl > 0) payload.speed_limit = sl;
  const bk = document.getElementById('optBackend').value; if (bk) payload.backend = bk;
  const cs = document.getElementById('optChecksum').value.trim(); if (cs) { payload.checksum = cs; payload.checksum_type = document.getElementById('optCsumType').value; }
  const out = document.getElementById('optOut').value.trim(); if (out) payload.output = out;
  if (document.getElementById('optExtract').checked) payload.extract = true;
  try {
    const r = await api('/api/add', payload);
    if (!r.ok) { toast(r.error || 'Add failed'); return; }
    document.getElementById('url').value = '';
    toast('Download queued');
    refresh();
  } catch (err) { toast(err.message); }
});

document.getElementById('qForm').addEventListener('submit', async e => {
  e.preventDefault();
  await api('/api/queue_add', {
    name: document.getElementById('qName').value.trim(),
    concurrency: parseInt(document.getElementById('qConc').value, 10) || 4,
    speed_limit: parseInt(document.getElementById('qLim').value, 10) || 0,
  });
  document.getElementById('qName').value = '';
  refreshQueues();
});

document.getElementById('sForm').addEventListener('submit', async e => {
  e.preventDefault();
  await api('/api/schedule', {
    kind: document.getElementById('sKind').value,
    at: document.getElementById('sAt').value.trim() || null,
    interval_seconds: parseInt(document.getElementById('sInt').value, 10) || 0,
    url: document.getElementById('sUrl').value.trim() || null,
    target: document.getElementById('sTarget').value.trim() || 'default',
  });
  document.getElementById('sUrl').value = '';
  refreshSchedules();
});

refresh();
setInterval(refresh, 1000);
</script></body></html>"""
