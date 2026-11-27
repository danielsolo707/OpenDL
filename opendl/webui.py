"""Simple attractive web dashboard for OpenDL daemon (no extra deps). Served at `GET /`."""
from __future__ import annotations

DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OpenDL</title>
<style>
 :root{--bg:#0f1220;--card:#181c2e;--fg:#e8eaf2;--dim:#9aa3b8;--accent:#7c5cff;--green:#3ecf8e;--red:#ff5d6c;--cyan:#38d6ff;--yellow:#ffcc66;}
 *{box-sizing:border-box}body{margin:0;background:radial-gradient(1200px 600px at 80% -10%,#241a4a,transparent),var(--bg);color:var(--fg);font:14px/1.5 ui-sans-serif,system-ui,Segoe UI,Roboto,Helvetica,Arial}
 header{display:flex;align-items:center;justify-content:space-between;padding:18px 24px;border-bottom:1px solid #262b45;position:sticky;top:0;background:rgba(15,18,32,.8);backdrop-filter:blur(8px)}
 h1{font-size:20px;margin:0;font-weight:800;letter-spacing:.3px}h1 span{color:var(--accent)}
 .pill{background:var(--card);border:1px solid #2a3050;border-radius:999px;padding:6px 12px;color:var(--dim);font-size:12px}
 .wrap{max-width:1100px;margin:24px auto;padding:0 16px}
 .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
 .stat{background:var(--card);border:1px solid #262b45;border-radius:14px;padding:14px 16px}
 .stat b{display:block;font-size:22px}.stat small{color:var(--dim);text-transform:uppercase;letter-spacing:.08em;font-size:11px}
 table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid #262b45;border-radius:14px;overflow:hidden}
 th,td{padding:10px 12px;text-align:left;border-bottom:1px solid #222742;vertical-align:middle}
 th{color:var(--dim);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.08em;background:#141830}
 tr:hover td{background:#1c2140}
 .bar{height:8px;border-radius:6px;background:#262b45;overflow:hidden;min-width:120px}.bar>i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--cyan))}
 .st{font-size:12px;padding:2px 8px;border-radius:999px;border:1px solid #2a3050}.active{color:var(--cyan)}.completed{color:var(--green)}.failed{color:var(--red)}.paused{color:var(--accent)}.queued{color:var(--yellow)}.canceled{color:var(--dim)}
 .name{max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.dim{color:var(--dim)}
 form{display:flex;gap:8px;margin:14px 0}input{flex:1;background:#12162a;border:1px solid #2a3050;color:var(--fg);border-radius:10px;padding:10px 12px}
 button{background:var(--accent);border:0;color:#fff;border-radius:10px;padding:10px 14px;font-weight:600;cursor:pointer}
 .empty{padding:24px;text-align:center;color:var(--dim)}
</style></head><body>
<header><h1>Open<span>DL</span> <span style="color:var(--dim);font-weight:500;font-size:13px">unified download manager · humans + agents</span></h1><span class="pill" id="conc">conc=…</span></header>
<div class="wrap">
 <div class="stats" id="stats"></div>
 <form id="addf"><input id="url" placeholder="https://example.com/file.zip  (or magnet:…)" autocomplete="off"><button>Add download</button></form>
 <table><thead><tr><th>File</th><th>Status</th><th>Progress</th><th>Speed</th><th>Size</th><th>ID</th><th>Actions</th></tr></thead><tbody id="rows"><tr><td colspan="7" class="empty">no downloads yet</td></tr></tbody></table>
</div>
<script>
const TOKEN = localStorage.getItem('opendl_token') || new URLSearchParams(location.search).get('token') || '';
if(new URLSearchParams(location.search).get('token')) localStorage.setItem('opendl_token', TOKEN);
const H={'Authorization':'Bearer '+TOKEN,'Content-Type':'application/json'};
const human=n=>{n=+n||0;const u=['B','K','M','G','T'];let i=0;while(n>=1024&&i<u.length-1){n/=1024;i++}return n.toFixed(1)+u[i]};
async function api(p,d){const r=await fetch(p,{method:d?'POST':'GET',headers:H,body:d?JSON.stringify(d):undefined});return r.json()}
async function op(kind,id){const map={pause:'/api/pause',resume:'/api/resume',cancel:'/api/cancel',rm:'/api/rm'};await api(map[kind],{id});refresh();}
async function refresh(){
 try{
  const [ls,st]=await Promise.all([api('/api/ls'),api('/api/status')]);
  const s=st.data||{};document.getElementById('conc').textContent='conc='+(s.active??0);
  document.getElementById('stats').innerHTML=
   `<div class=stat><b>${s.total??0}</b><small>total</small></div>`+
   `<div class=stat><b>${s.active??0}</b><small>active</small></div>`+
   `<div class=stat><b>${s.completed??0}</b><small>done</small></div>`+
   `<div class=stat><b>${human(s.downloading_bytes_per_sec??0)}/s</b><small>speed</small></div>`;
  const jobs=(ls.data||[]).slice().sort((a,b)=>(b.created||0)-(a.created||0));
  const tb=document.getElementById('rows');
  if(!jobs.length){tb.innerHTML='<tr><td colspan=7 class=empty>no downloads yet</td></tr>';return}
  tb.innerHTML=jobs.map(j=>`<tr>
    <td class=name title="${(j.filename||'').replace(/"/g,'')}">${j.filename||''}</td>
    <td><span class="st ${j.status}">${j.status}</span></td>
    <td><div class=bar><i style="width:${Math.min(100,j.progress||0)}%"></i></div> <span class=dim>${(j.progress||0).toFixed(1)}%</span></td>
    <td>${j.speed?human(j.speed)+'/s':'-'}</td><td>${j.total?human(j.total):'-'}</td><td class=dim>${j.id}</td><td><button onclick="op('pause','${j.id}')">⏸</button> <button onclick="op('resume','${j.id}')">▶</button> <button onclick="op('cancel','${j.id}')">⏹</button> <button onclick="op('rm','${j.id}')">🗑</button></td></tr>`).join('');
 }catch(e){}
}
document.getElementById('addf').addEventListener('submit',async e=>{e.preventDefault();const u=document.getElementById('url').value.trim();if(!u)return;await api('/api/add',{url:u});document.getElementById('url').value='';refresh();});
refresh();setInterval(refresh,1000);
</script></body></html>"""

