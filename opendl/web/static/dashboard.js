/* ═════════════ 6 Curated Sea Glass Themes (5 Dark + 1 Light) ═════════════ */
const THEMES = [
  {
    name:'Abyssal', short:'Abyssal', light:false, bg:'#070a12', glow:'rgba(105,118,255,.12)', glow2:'rgba(34,211,238,.07)',
    surf:['#161e34','#0c1121','#eaf0ff','#8a9bff'],
    ind: ['#333b7a','#1f2454','#f2f4ff','#8d9bff'],
    cya: ['#12384b','#0b2333','#e2fbff','#38e8df'],
    amb: ['#3d2f16','#261c0d','#fff4d6','#fbbf24'],
    vio: ['#372054','#211236','#f5e8ff','#c084fc'],
    eme: ['#12382c','#0a241c','#e0fff2','#34d399'],
    cor: ['#451c27','#2b1018','#ffe6ea','#fb7185']
  },
  {
    name:'Obsidian Reef', short:'Obsidian', light:false, bg:'#060f11', glow:'rgba(45,212,191,.12)', glow2:'rgba(56,189,248,.07)',
    surf:['#12252c','#09151a','#e6fbfc','#38e8df'],
    ind: ['#1a4659','#0f2d3b','#e8f9ff','#38bdf8'],
    cya: ['#114242','#0a292a','#e0fffd','#2dd4bf'],
    amb: ['#3d3118','#261d0e','#fff5d6','#facc15'],
    vio: ['#2d244d','#1b1533','#efe8ff','#a78bfa'],
    eme: ['#134232','#0b2b20','#e2ffef','#4ade80'],
    cor: ['#472126','#2c1317','#ffe8eb','#fb7185']
  },
  {
    name:'Amethyst', short:'Amethyst', light:false, bg:'#0b0714', glow:'rgba(192,132,252,.13)', glow2:'rgba(244,114,182,.07)',
    surf:['#201738','#130d22','#f2ebff','#c084fc'],
    ind: ['#4c2b82','#301957','#f8f0ff','#d8b4fe'],
    cya: ['#1a3552','#102136','#e6f7ff','#60a5fa'],
    amb: ['#422f1a','#291c0f','#fff3db','#fbbf24'],
    vio: ['#4b2063','#2e123f','#fce8ff','#e879f9'],
    eme: ['#163b33','#0c241f','#e2fff6','#34d399'],
    cor: ['#4f1e32','#32111f','#ffe6f0','#f472b6']
  },
  {
    name:'Volcanic', short:'Volcanic', light:false, bg:'#100a08', glow:'rgba(251,146,60,.12)', glow2:'rgba(244,63,94,.07)',
    surf:['#271c18','#17100d','#fff0e8','#fb923c'],
    ind: ['#542f1c','#361c0f','#fff3eb','#fb923c'],
    cya: ['#1b3842','#10232a','#e6faff','#38bdf8'],
    amb: ['#4a3514','#2e200b','#fff6d6','#facc15'],
    vio: ['#3d2345','#26142c','#f7e8ff','#c084fc'],
    eme: ['#1a3827','#0f2418','#e4ffef','#4ade80'],
    cor: ['#541e22','#361114','#ffe6e8','#fb7185']
  },
  {
    name:'Lunar Slate', short:'Lunar', light:false, bg:'#090c11', glow:'rgba(148,163,184,.11)', glow2:'rgba(96,165,250,.06)',
    surf:['#1b222e','#10151d','#eef3fa','#94a3b8'],
    ind: ['#2c3c5c','#1a253b','#eef5ff','#60a5fa'],
    cya: ['#183642','#0e222b','#e6fbff','#22d3ee'],
    amb: ['#3d331d','#261f11','#fff6db','#fbbf24'],
    vio: ['#322647','#1f172e','#f3ebff','#a78bfa'],
    eme: ['#16382d','#0d241c','#e2fff4','#34d399'],
    cor: ['#452126','#2b1317','#ffe8eb','#fb7185']
  },
  {
    name:'Sea Glass Light', short:'Sea Glass', light:true, bg:'#f1f2ef', glow:'rgba(154,166,244,.22)', glow2:'rgba(146,227,214,.20)',
    surf:['#fafaf8','#e8eae7','#232940','#4e5ce6'],
    ind: ['#c8cafe','#98a5f5','#1f2775','#4e5ce6'],
    cya: ['#c9f5ef','#96e3d8','#0c5452','#0e9f99'],
    amb: ['#feeeb9','#f6c774','#5e340a','#c97a12'],
    vio: ['#f0bef5','#da90ee','#541970','#9d3bc7'],
    eme: ['#d2f7cc','#9ee59b','#185424','#1d8f44'],
    cor: ['#fde4e1','#f8c6c0','#8c1816','#c9332b']
  }
];

/* ═════════════ Optional Soft Audio Feedback ═════════════ */
const SFX = (()=>{
  let ctx = null;
  let enabled = localStorage.getItem('opendl_sfx') !== '0';
  function ensure(){
    if(!enabled) return null;
    if(!ctx){ const AC = window.AudioContext || window.webkitAudioContext; if(!AC) return null; ctx = new AC(); }
    if(ctx.state === 'suspended') ctx.resume().catch(()=>{});
    return ctx;
  }
  function tap(freq=640, dur=0.065, vol=0.036){
    const c = ensure(); if(!c) return;
    const t = c.currentTime, o = c.createOscillator(), g = c.createGain();
    o.type = 'sine';
    o.frequency.setValueAtTime(freq, t);
    o.frequency.exponentialRampToValueAtTime(freq * 0.80, t + dur);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.linearRampToValueAtTime(vol, t + 0.005);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g); g.connect(c.destination);
    o.start(t); o.stop(t + dur + 0.01);
  }
  function glide(){ tap(460, 0.08, 0.028); }
  function chime(){
    const c = ensure(); if(!c) return;
    [523.25, 659.25, 783.99].forEach((f, i)=>{
      const t = c.currentTime + i * 0.045, o = c.createOscillator(), g = c.createGain();
      o.type = 'sine'; o.frequency.setValueAtTime(f, t);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.linearRampToValueAtTime(0.028, t + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.24);
      o.connect(g); g.connect(c.destination);
      o.start(t); o.stop(t + 0.26);
    });
  }
  return {tap, glide, chime, setEnabled:v=>{enabled=!!v; localStorage.setItem('opendl_sfx', enabled?'1':'0');}, isEnabled:()=>enabled};
})();

/* ═════════════ Session Auth & Core Utilities ═════════════ */
// Browser auth uses an HttpOnly; SameSite=Strict session cookie issued by POST /api/auth/login.
// Never read tokens from URL query parameters and never persist tokens in localStorage.
// `opendl web` may open the dashboard with a one-time #pair=... fragment; it is
// exchanged immediately and stripped from the address bar (fragments never reach the server).
try { localStorage.removeItem('opendl_token'); } catch (_) {}
let lastRotatedToken = '';
let pairBootstrapCode = '';
let manualSignedOut = false;
let autoLocalAuthAttempted = false;
function isLocalLoopbackPage(){
  return /^(127\.0\.0\.1|localhost|\[::1\]|::1)$/i.test(location.hostname || '');
}

function capturePairCodeFromFragment(){
  try{
    const m = /^#pair=([^&]+)/.exec(location.hash || '');
    if(!m) return;
    pairBootstrapCode = decodeURIComponent(m[1]);
    history.replaceState(null, '', location.pathname + location.search);
  }catch(_){ pairBootstrapCode = ''; }
}
async function tryPairBootstrap(){
  const code = pairBootstrapCode;
  pairBootstrapCode = '';
  if(!code) return false;
  try{
    const r = await api('/api/auth/pair', {code});
    if(r && r.ok) return true;
  }catch(_){}
  return false;
}

const root = document.documentElement, $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const reduce = matchMedia('(prefers-reduced-motion:reduce)').matches;
const KB = 1024, MB = 1024 * KB, GB = 1024 * MB;

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function fmtBytes(b){
  b = Number(b) || 0;
  if(b <= 0) return '0 B';
  const u = ['B','KB','MB','GB','TB'];
  const i = Math.min(u.length - 1, Math.floor(Math.log(b) / Math.log(1024)));
  return (b / Math.pow(1024, i)).toFixed(i >= 2 ? 1 : 0) + ' ' + u[i];
}
function fmtSpeed(bps){ return (Number(bps) || 0) > 0 ? fmtBytes(bps) + '/s' : '0 B/s'; }
function fmtEta(j){
  if(j.status !== 'active' || !j.total || !j.speed || j.speed <= 0) return '';
  const sec = Math.max(0, (j.total - j.downloaded) / j.speed);
  if(sec < 60) return Math.ceil(sec) + 's';
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return m < 60 ? `${m}m ${String(s).padStart(2,'0')}s` : `${Math.floor(m/60)}h ${String(m%60).padStart(2,'0')}m`;
}
function fmtDur(sec){
  if(sec == null || sec <= 0) return '';
  if(sec < 60) return `${Number(sec).toFixed(1)}s`;
  const s = Math.round(sec), m = Math.floor(s / 60), rem = s % 60;
  return m < 60 ? `${m}m ${rem}s` : `${Math.floor(m/60)}h ${m%60}m`;
}
function fmtTs(ts){
  if(!ts) return '—';
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
}
function fmtDateTs(ts){
  if(!ts) return '';
  const d = new Date(ts * 1000);
  return d.toLocaleString([], {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit'});
}
function parseEvData(raw){
  if(!raw) return {};
  if(typeof raw === 'object') return raw;
  try{ return JSON.parse(raw); }catch(_){ return {text:String(raw)}; }
}
function prioLabelFor(p){
  const v = Number(p) || 0;
  if(v > 0) return 'High';
  if(v < 0) return 'Low';
  return 'Normal';
}
function extractUrlsFromText(text){
  if(!text) return [];
  const raw = String(text).trim();
  const lines = raw.split(/[\r\n\s]+/).map(s => s.trim()).filter(Boolean);
  return lines.filter(l => /^(https?:\/\/|magnet:\?)/i.test(l));
}

/* ═════════════ Application State ═════════════ */
const state = {
  themeIdx: Math.max(0, Math.min(THEMES.length - 1, parseInt(localStorage.getItem('opendl_sg_theme') || '0', 10) || 0)),
  spotlight: localStorage.getItem('opendl_spotlight') === '1',
  polling: true,
  connected: false,
  authError: false,
  authModalShown: false,
  activeView: 'downloads',
  statusFilter: 'all',
  queueFilter: '',
  searchQuery: '',
  sortBy: localStorage.getItem('opendl_sort_by') || 'created',
  sortDir: localStorage.getItem('opendl_sort_dir') || 'desc',
  prevConc: Math.max(2, parseInt(localStorage.getItem('opendl_prev_conc') || '4', 10) || 4),
  addMode: 'single',
  evFilter: 'all',
  mcpMode: 'stdio',
  drTab: localStorage.getItem('opendl_dock_tab') || 'progress',
  dockMinimized: false,
  selectedId: null,
  selectedDetail: null,
  checkedIds: new Set(),
  lastCheckedIdx: null,
  visibleIds: [],
  ctxJobId: null,
  jobs: [],
  stats: {total:0, active:0, queued:0, paused:0, completed:0, failed:0, canceled:0, missing:0, downloading_bytes_per_sec:0, max_concurrent:4},
  queues: [],
  schedules: [],
  events: [],
  config: {
    download_dir: '', db: '', max_concurrent: 4, default_connections: 4,
    backend: 'auto', speed_limit: 0, auto_categorize: false,
    proxy_mode: 'system', proxy_url: '', duplicate_policy: 'smart',
    domain_limits: {}, domain_auth: {}, aria2c_available: false, ytdlp_available: false, version: '-'
  },
  throughput: new Array(40).fill(0),
  peakSpeed: 0,
  sessionBytes: 0,
  lastPollAt: performance.now(),
  visualPct: new Map(),
  confirmCb: null
};

/* ═════════════ API Transport ═════════════ */
async function api(path, data=undefined){
  const headers = {'Content-Type':'application/json'};
  if(data !== undefined) headers['X-OpenDL-CSRF'] = '1';
  const res = await fetch(path, {
    method: data !== undefined ? 'POST' : 'GET',
    credentials: 'same-origin',
    headers,
    body: data !== undefined ? JSON.stringify(data) : undefined
  });
  const payload = await res.json().catch(()=>({ok:false, error:'HTTP ' + res.status}));
  if(res.status === 401){
    const err = new Error('Unauthorized — valid daemon token required');
    err.code = 401;
    throw err;
  }
  if(!res.ok && !payload.error) payload.error = 'HTTP ' + res.status;
  return payload;
}

function setConnState(mode, text){
  const dot = $('#connDot'), txt = $('#connTxt'), banner = $('#errBanner');
  dot.classList.remove('offline', 'warn');
  if(mode === 'ok'){
    state.connected = true; state.authError = false; state.authModalShown = false;
    txt.textContent = text || 'Connected';
    banner.classList.remove('show');
  } else if(mode === 'auth'){
    state.connected = false; state.authError = true;
    dot.classList.add('warn');
    txt.textContent = 'Auth required';
    $('#errText').textContent = text || 'Daemon token required or invalid';
    $('#openAuthBtn').style.display = 'inline-flex';
    banner.classList.add('show');
  } else {
    state.connected = false;
    dot.classList.add('offline');
    txt.textContent = text || 'Offline';
    $('#errText').textContent = text || 'Cannot reach OpenDL daemon';
    $('#openAuthBtn').style.display = 'none';
    banner.classList.add('show');
  }
}

/* ═════════════ Theme System ═════════════ */
function applyTheme(idx){
  state.themeIdx = idx;
  localStorage.setItem('opendl_sg_theme', String(idx));
  const T = THEMES[idx], s = root.style;
  document.body.classList.toggle('theme-light', !!T.light);
  s.setProperty('--bg', T.bg);
  s.setProperty('--bg-glow', T.glow);
  s.setProperty('--bg-glow2', T.glow2);
  ['surf','ind','cya','amb','vio','eme','cor'].forEach(k => {
    s.setProperty(`--${k}-a`, T[k][0]);
    s.setProperty(`--${k}-b`, T[k][1]);
    s.setProperty(`--${k}-i`, T[k][2]);
    s.setProperty(`--${k}-acc`, T[k][3]);
  });
  if(T.light){
    s.setProperty('--spec-base', '.50');
    s.setProperty('--sh-mid', 'rgba(30,40,65,.14)');
    s.setProperty('--rim-hi', 'rgba(255,255,255,.90)'); s.setProperty('--rim-soft', 'rgba(60,75,110,.15)');
    s.setProperty('--inset-bg', 'rgba(255,255,255,.58)'); s.setProperty('--input-bg', 'rgba(255,255,255,.85)');
    s.setProperty('--border-sub', 'rgba(30,40,70,.12)'); s.setProperty('--border-row', 'rgba(30,40,70,.08)');
    s.setProperty('--pill-bg', 'rgba(30,40,70,.08)'); s.setProperty('--row-hover', 'rgba(30,40,70,.06)');
    s.setProperty('--table-head', 'rgba(242,243,240,.97)');
    s.setProperty('--sb-thumb', 'rgba(40,55,95,.22)'); s.setProperty('--sb-thumb-hi', 'rgba(40,55,95,.42)');
  } else {
    s.setProperty('--spec-base', '.10');
    s.setProperty('--sh-mid', 'rgba(0,0,0,.50)');
    s.setProperty('--rim-hi', 'rgba(255,255,255,.18)'); s.setProperty('--rim-soft', 'rgba(255,255,255,.09)');
    s.setProperty('--inset-bg', 'rgba(4,7,16,.48)'); s.setProperty('--input-bg', 'rgba(3,6,14,.64)');
    s.setProperty('--border-sub', 'rgba(255,255,255,.09)'); s.setProperty('--border-row', 'rgba(255,255,255,.05)');
    s.setProperty('--pill-bg', 'rgba(255,255,255,.07)'); s.setProperty('--row-hover', 'rgba(255,255,255,.05)');
    s.setProperty('--table-head', 'rgba(12,17,32,.97)');
    s.setProperty('--sb-thumb', 'rgba(165,190,255,.18)'); s.setProperty('--sb-thumb-hi', 'rgba(165,190,255,.38)');
  }
  $('#themeShort').textContent = T.short || T.name;
  renderThemeGrid();
  if(window.OpenDLDock) window.OpenDLDock.onThemeChange();
}

function renderThemeGrid(){
  $('#themeGrid').innerHTML = THEMES.map((t, i) => `
    <button type="button" class="theme-swatch ${i === state.themeIdx ? 'sel' : ''}" data-tidx="${i}">
      <div class="swatch-dots">
        <i style="background:${t.surf[0]}"></i>
        <i style="background:${t.ind[3]}"></i>
        <i style="background:${t.cya[3]}"></i>
      </div>
      <div class="swatch-name">${esc(t.name)}</div>
    </button>`).join('');
}

/* Optional Pointer Spotlight */
const bloomEl = $('#spotlight-bloom');
let spX = null, spY = null, spPend = false;
addEventListener('pointermove', e => {
  if(!state.spotlight) return;
  spX = e.clientX; spY = e.clientY;
  if(!spPend){
    spPend = true;
    requestAnimationFrame(() => {
      spPend = false;
      if(spX !== null && state.spotlight && bloomEl){
        bloomEl.style.transform = `translate3d(${spX}px,${spY}px,0)`;
      }
    });
  }
}, {passive:true});

/* ═════════════ Toast & Confirm Modal ═════════════ */
let toastT, toastCb = null;
function toast(msg, act='OK', cb=null){
  $('#tMsg').textContent = msg; $('#tAct').textContent = act; toastCb = cb;
  $('#toast').classList.add('show');
  clearTimeout(toastT); toastT = setTimeout(()=>$('#toast').classList.remove('show'), 3400);
}
$('#tAct').addEventListener('click', () => {
  SFX.tap(700);
  $('#toast').classList.remove('show');
  if(toastCb){ const f = toastCb; toastCb = null; f(); }
});

function openConfirm({title, msg, checkLabel=null, checkDefault=false, okText='Confirm', onOk}){
  $('#confirmTitle').textContent = title;
  $('#confirmMsg').textContent = msg;
  const wrap = $('#confirmCheckWrap'), chk = $('#confirmCheck');
  if(checkLabel){
    wrap.style.display = 'flex';
    $('#confirmCheckLbl').textContent = checkLabel;
    chk.checked = !!checkDefault;
  } else {
    wrap.style.display = 'none';
    chk.checked = false;
  }
  $('#confirmOkBtn').textContent = okText;
  state.confirmCb = () => onOk(chk.checked);
  $('#confirmModal').classList.add('open');
}
$('#confirmOkBtn').addEventListener('click', async () => {
  const cb = state.confirmCb; state.confirmCb = null;
  $('#confirmModal').classList.remove('open');
  if(cb) await cb();
});

/* ═════════════ Counts, Header, Sidebar Queue Filter & Status Bar ═════════════ */
function catKindOf(j){
  const c = (j.category || '').toLowerCase();
  if(c === 'video') return 'video';
  if(c === 'music' || c === 'audio') return 'audio';
  if(c === 'archive') return 'archive';
  if(c === 'image') return 'image';
  if(c === 'program' || c === 'software') return 'program';
  const name = String(j.filename || j.url || '').toLowerCase().split(/[?#]/)[0];
  if(/\.(zip|tar|gz|tgz|7z|rar|bz2|xz|zst)$/.test(name)) return 'archive';
  if(/\.(mp4|mkv|webm|mov|avi|m3u8|ts|flv)$/.test(name)) return 'video';
  if(/\.(mp3|flac|wav|ogg|aac|m4a|opus)$/.test(name)) return 'audio';
  if(/\.(png|jpe?g|webp|gif|svg|avif|bmp|ico)$/.test(name)) return 'image';
  if(/\.(exe|msi|dmg|pkg|deb|rpm|appimage|iso|apk)$/.test(name)) return 'program';
  return 'file';
}
function catIconId(j){
  const k = catKindOf(j);
  if(k === 'video') return 'i-video';
  if(k === 'audio') return 'i-music';
  if(k === 'archive') return 'i-archive';
  if(k === 'image') return 'i-image';
  return 'i-file';
}

function renderCounts(){
  const s = state.stats, dls = state.jobs;
  const total = s.total ?? dls.length;
  const act = s.active ?? dls.filter(d=>d.status==='active').length;
  const miss = s.missing ?? dls.filter(d=>d.status==='completed' && d.file_missing).length;
  const donePresent = Math.max(0, (s.completed ?? dls.filter(d=>d.status==='completed').length) - miss);
  const failed = s.failed ?? dls.filter(d=>d.status==='failed').length;
  const canc = s.canceled ?? dls.filter(d=>d.status==='canceled').length;

  $('#cAll').textContent = total;
  $('#cActive').textContent = act;
  $('#bAll').textContent = total;
  $('#bAll').style.display = total ? '' : 'none';
  $('#bAct').textContent = act;
  $('#bAct').style.display = act ? '' : 'none';
  $('#bFail').textContent = failed;
  $('#bFail').style.display = failed ? '' : 'none';
  $('#bMiss').textContent = miss;
  $('#bMiss').style.display = miss ? '' : 'none';
  $('#cQueued').textContent = s.queued ?? dls.filter(d=>d.status==='queued').length;
  $('#cPaused').textContent = s.paused ?? dls.filter(d=>d.status==='paused').length;
  $('#cDone').textContent = donePresent;
  $('#cFailed').textContent = failed;
  $('#cMissing').textContent = miss;
  $('#cCanceled').textContent = canc;
  $('#navMissingItem').style.display = (miss > 0 || state.statusFilter === 'missing') ? 'flex' : 'none';
  $('#navCanceledItem').style.display = (canc > 0 || state.statusFilter === 'canceled') ? 'flex' : 'none';

  const missBtn = $('#missingAlertBtn');
  if(miss > 0){
    missBtn.style.display = 'inline-flex';
    $('#missingAlertTxt').textContent = `${miss} missing`;
  } else {
    missBtn.style.display = 'none';
  }

  $('#cQueues').textContent = state.queues.length;
  $('#cSched').textContent = state.schedules.length;
  $('#cEvents').textContent = state.events.length;
  renderSidebarQueueFilters();
  updateHeaderMeta();
  renderStatusBarControls();
}

function renderSidebarQueueFilters(){
  const qNames = [...new Set([...state.queues.map(q => q.name), ...state.jobs.map(j => j.queue || 'default')])].filter(Boolean);
  const group = $('#sbQueueFilterGroup');
  if(qNames.length <= 1){
    group.style.display = 'none';
    if(state.queueFilter){ state.queueFilter = ''; }
    return;
  }
  group.style.display = 'flex';
  $('#sbQueueFilterList').innerHTML = qNames.map(n =>
    `<button type="button" class="sb-q-btn ${state.queueFilter === n ? 'active' : ''}" data-qfilter="${esc(n)}">${esc(n)}</button>`
  ).join('');
}

function updateHeaderMeta(){
  const labels = {
    all:'All Downloads', active:'Active Downloads', queued:'Queued',
    paused:'Paused', completed:'Completed', failed:'Failed', missing:'Missing on Disk', canceled:'Canceled'
  };
  const viewNames = {
    downloads: labels[state.statusFilter] || 'Downloads',
    queues:'Queues', schedules:'Schedules', events:'Events & Audit', settings:'Settings'
  };
  $('#viewTitle').textContent = viewNames[state.activeView] || 'OpenDL';

  const qChip = $('#activeQueueChip');
  if(state.activeView === 'downloads' && state.queueFilter){
    qChip.style.display = 'inline-flex';
    qChip.textContent = `queue: ${state.queueFilter} ×`;
  } else {
    qChip.style.display = 'none';
  }

  const act = state.stats.active ?? 0;
  const qd = state.stats.queued ?? 0;
  const conc = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  const modeStr = conc === 1 ? '1-by-1 sequential' : `up to ${conc} parallel`;
  $('#viewSub').textContent = state.connected
    ? `${act} active · ${qd} queued · ${modeStr}`
    : (state.authError ? 'Authorization required' : 'Reconnecting to daemon…');
}

function renderStatusBarControls(){
  const conc = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  if(conc > 1){
    state.prevConc = conc;
    localStorage.setItem('opendl_prev_conc', String(conc));
  }
  const seqBtn = $('#seqModeBtn');
  seqBtn.classList.toggle('seq', conc === 1);
  $('#seqModeLbl').textContent = conc === 1 ? 'SEQ 1-BY-1' : `conc ${conc}`;
}

function renderSpark(){
  const data = state.throughput, W = 120, H = 22, pad = 2;
  const max = Math.max(1024 * 64, ...data) * 1.15;
  const pts = data.map((v, i) => [(i / (data.length - 1)) * W, H - pad - (v / max) * (H - pad * 2)]);
  let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
  for(let i = 1; i < pts.length; i++){
    const [x0, y0] = pts[i-1], [x1, y1] = pts[i], cx = ((x0 + x1)/2).toFixed(1);
    d += ` C ${cx} ${y0.toFixed(1)}, ${cx} ${y1.toFixed(1)}, ${x1.toFixed(1)} ${y1.toFixed(1)}`;
  }
  $('#sparkLine').setAttribute('d', d);
  $('#sparkArea').setAttribute('d', d + ` L ${W} ${H} L 0 ${H} Z`);
  const curSpd = data[data.length - 1] || 0;
  $('#liveSpeed').textContent = fmtSpeed(curSpd);
  $('#peakLbl').textContent = 'Peak ' + fmtSpeed(state.peakSpeed);
  $('#sessLbl').textContent = fmtBytes(state.sessionBytes);
}

/* ═════════════ Downloads Table (Sort, Multi-Select, Clean Row Actions) ═════════════ */
let wavePhase = 0;
function wavePath(pct, active){
  const W = 170, hx = Math.max(2, Math.min(W - 2, (pct / 100) * W));
  if(!active || reduce) return `M 2 5 L ${hx.toFixed(1)} 5`;
  let d = 'M 2 5';
  for(let x = 2; x <= hx; x += 3){
    const taper = Math.min(1, (x - 2) / 10);
    d += ` L ${x} ${(5 + 1.8 * taper * Math.sin(x * 0.44 + wavePhase)).toFixed(2)}`;
  }
  return d;
}

function strokeColorFor(status, fileMissing){
  if(status === 'completed' && fileMissing) return 'var(--amb-acc)';
  if(status === 'completed') return 'var(--eme-acc)';
  if(status === 'failed') return 'var(--cor-acc)';
  if(status === 'paused') return 'rgba(180,192,216,.48)';
  if(status === 'canceled') return 'rgba(150,160,180,.38)';
  return 'var(--cya-acc)';
}

function originTagHtml(j){
  const meta = j.meta && typeof j.meta === 'object' ? j.meta : {};
  if(meta.origin === 'mcp') return `<span class="origin-tag mcp">MCP</span>`;
  return '';
}

function buildPrimaryActionHtml(j){
  const st = j.status;
  const isMissing = st === 'completed' && Boolean(j.file_missing);
  let primary = '';
  if(st === 'active' || st === 'queued'){
    primary = `<button class="ico-btn" type="button" data-act="pause" data-id="${esc(j.id)}" title="Pause"><svg class="i"><use href="#i-pause"/></svg></button>`;
  } else if(st === 'paused'){
    primary = `<button class="ico-btn" type="button" data-act="resume" data-id="${esc(j.id)}" title="Resume"><svg class="i"><use href="#i-play"/></svg></button>`;
  } else if(st === 'failed' || st === 'canceled' || isMissing){
    primary = `<button class="ico-btn" type="button" data-act="retry" data-id="${esc(j.id)}" title="${isMissing ? 'Re-download missing file' : 'Retry'}"><svg class="i"><use href="#i-retry"/></svg></button>`;
  }
  return `
    ${primary}
    <button class="ico-btn" type="button" data-act="ctx" data-id="${esc(j.id)}" title="More actions (or right-click row)"><svg class="i"><use href="#i-more"/></svg></button>
  `;
}

function createJobRow(j){
  const tr = document.createElement('tr');
  tr.className = 'dl-row';
  tr.dataset.id = j.id;
  tr.innerHTML = `
    <td class="col-chk"><input type="checkbox" class="row-chk js-chk" aria-label="Select download"></td>
    <td>
      <div class="file-cell">
        <div class="file-ico" data-cat="${catKindOf(j)}"><svg class="i"><use href="#${catIconId(j)}"/></svg></div>
        <div class="file-meta">
          <div class="file-name"></div>
          <div class="file-sub"></div>
          <div class="file-err" style="display:none"></div>
        </div>
      </div>
    </td>
    <td><span class="status-pill"></span></td>
    <td class="prog-cell">
      <div class="prog-top"><span class="mono js-pct">0%</span><span class="mono js-done" style="opacity:.62"></span></div>
      <div class="prog-track">
        <svg viewBox="0 0 170 10" preserveAspectRatio="none">
          <line x1="2" y1="5" x2="168" y2="5" stroke="currentColor" stroke-opacity=".14" stroke-width="2.5" stroke-linecap="round"/>
          <path class="dl-wave" fill="none" stroke-width="2.5" stroke-linecap="round"/>
        </svg>
      </div>
    </td>
    <td class="mono js-spd"></td>
    <td class="mono js-size" style="opacity:.8"></td>
    <td class="mono js-eta" style="opacity:.7"></td>
    <td class="js-pri"></td>
    <td><div class="row-acts"></div></td>
  `;
  patchJobRow(tr, j);
  return tr;
}

function patchJobRow(tr, j){
  const isChecked = state.checkedIds.has(j.id);
  tr.classList.toggle('selected', state.selectedId === j.id);
  tr.classList.toggle('checked', isChecked);
  const chk = tr.querySelector('.js-chk');
  if(chk.checked !== isChecked) chk.checked = isChecked;

  const name = j.filename || j.url || j.id;
  const nameEl = tr.querySelector('.file-name');
  if(nameEl.textContent !== name){ nameEl.textContent = name; nameEl.title = j.url || name; }

  const icoWrap = tr.querySelector('.file-ico');
  const wantCat = catKindOf(j);
  if(icoWrap && icoWrap.dataset.cat !== wantCat) icoWrap.dataset.cat = wantCat;
  const icoUse = tr.querySelector('.file-ico use');
  const wantIco = '#' + catIconId(j);
  if(icoUse.getAttribute('href') !== wantIco) icoUse.setAttribute('href', wantIco);

  const distinctQs = new Set(state.jobs.map(x => x.queue || 'default'));
  const multiQ = state.queues.length > 1 || distinctQs.size > 1 || (j.queue && j.queue !== 'default');
  const subKey = `${multiQ ? j.queue : ''}|${j.category||''}|${(j.meta&&j.meta.origin)||''}`;
  if(tr.dataset.subKey !== subKey){
    tr.dataset.subKey = subKey;
    const cat = j.category ? `<span class="cat-tag">${esc(j.category)}</span>` : '';
    const qBit = multiQ ? `<span>${esc(j.queue)}</span>` : '';
    tr.querySelector('.file-sub').innerHTML = `${originTagHtml(j)}${cat}${qBit}`;
  }

  const isMissing = j.status === 'completed' && Boolean(j.file_missing);
  const errEl = tr.querySelector('.file-err');
  if(j.error){
    errEl.style.display = 'block';
    errEl.style.color = 'var(--cor-acc)';
    if(errEl.textContent !== j.error){ errEl.textContent = j.error; errEl.title = j.error; }
  } else if(isMissing){
    const msg = 'File missing on disk (deleted or moved)';
    errEl.style.display = 'block';
    errEl.style.color = 'var(--amb-acc)';
    if(errEl.textContent !== msg){ errEl.textContent = msg; errEl.title = j.dest || msg; }
  } else {
    errEl.style.display = 'none';
  }

  const pill = tr.querySelector('.status-pill');
  const pillCls = 'status-pill ' + (isMissing ? 'st-missing' : ('st-' + j.status));
  const pillTxt = isMissing ? 'missing' : j.status;
  if(pill.className !== pillCls) pill.className = pillCls;
  if(pill.textContent !== pillTxt) pill.textContent = pillTxt;

  const isStreaming = (j.status === 'active' && !(Number(j.total) > 0));
  const targetPct = Math.min(100, Math.max(0, Number(j.progress) || 0));
  if(!state.visualPct.has(j.id)) state.visualPct.set(j.id, targetPct);
  const visPct = state.visualPct.get(j.id);
  const pctEl = tr.querySelector('.js-pct');
  if(isStreaming){
    pctEl.textContent = 'Stream';
    pctEl.classList.add('streaming');
  } else {
    const pctFmt = (targetPct <= 0 || targetPct >= 100) ? Math.round(targetPct) + '%' : (targetPct < 10 ? targetPct.toFixed(1) + '%' : Math.round(targetPct) + '%');
    pctEl.textContent = pctFmt;
    pctEl.classList.remove('streaming');
  }
  tr.querySelector('.js-done').textContent = j.downloaded > 0 && j.status !== 'completed' ? fmtBytes(j.downloaded) : '';

  const wave = tr.querySelector('.dl-wave');
  wave.dataset.wid = j.id;
  wave.setAttribute('stroke', strokeColorFor(j.status, isMissing));
  if(j.status !== 'active'){
    state.visualPct.set(j.id, targetPct);
    wave.setAttribute('d', wavePath(targetPct, false));
  } else if(isStreaming){
    wave.setAttribute('d', wavePath(100, true));
  } else {
    wave.setAttribute('d', wavePath(visPct, true));
  }

  const isAct = j.status === 'active';
  const spdCell = tr.querySelector('.js-spd');
  spdCell.style.color = isAct ? 'var(--cya-acc)' : 'inherit';
  spdCell.style.opacity = isAct ? '1' : '.35';
  spdCell.textContent = isAct && j.speed > 0 ? fmtSpeed(j.speed) : '';

  let sizeTxt = '';
  if(Number(j.total) > 0) sizeTxt = fmtBytes(j.total);
  else if(Number(j.downloaded) > 0) sizeTxt = j.status === 'completed' ? fmtBytes(j.downloaded) : `${fmtBytes(j.downloaded)} / ?`;
  tr.querySelector('.js-size').textContent = sizeTxt;
  tr.querySelector('.js-eta').textContent = fmtEta(j);

  const pv = Number(j.priority) || 0;
  const priKey = pv > 0 ? 'hi' : (pv < 0 ? 'lo' : 'nm');
  if(tr.dataset.priKey !== priKey){
    tr.dataset.priKey = priKey;
    tr.querySelector('.js-pri').innerHTML = pv > 0
      ? '<span class="prio-tag p-high">▲ High</span>'
      : (pv < 0 ? '<span class="prio-tag p-low">▽ Low</span>' : '');
  }

  const actKey = j.status + (isMissing ? ':missing' : '');
  if(tr.dataset.actStatus !== actKey){
    tr.dataset.actStatus = actKey;
    tr.querySelector('.row-acts').innerHTML = buildPrimaryActionHtml(j);
  }
}

function sortJobs(list){
  const dir = state.sortDir === 'asc' ? 1 : -1;
  const k = state.sortBy;
  return list.slice().sort((a, b) => {
    let cmp = 0;
    if(k === 'name') cmp = (a.filename || a.url || '').localeCompare(b.filename || b.url || '', undefined, {numeric:true, sensitivity:'base'});
    else if(k === 'status') cmp = (a.status || '').localeCompare(b.status || '');
    else if(k === 'progress') cmp = (a.progress || 0) - (b.progress || 0);
    else if(k === 'speed') cmp = (a.speed || 0) - (b.speed || 0);
    else if(k === 'size') cmp = (a.total || a.downloaded || 0) - (b.total || b.downloaded || 0);
    else if(k === 'priority') cmp = (a.priority || 0) - (b.priority || 0);
    else cmp = (a.created || 0) - (b.created || 0);
    if(cmp !== 0) return cmp * dir;
    return (b.created || 0) - (a.created || 0);
  });
}

function renderSortHeaders(){
  $$('.dl-table th.sortable').forEach(th => {
    const active = th.dataset.sort === state.sortBy;
    th.classList.toggle('sort-active', active);
    th.querySelector('.sort-ind').textContent = active ? (state.sortDir === 'asc' ? '↑' : '↓') : '';
  });
}

function syncBulkBar(){
  const existing = new Set(state.jobs.map(j => j.id));
  for(const id of [...state.checkedIds]){
    if(!existing.has(id)) state.checkedIds.delete(id);
  }
  const n = state.checkedIds.size;
  const bar = $('#bulkBar');
  bar.classList.toggle('show', n > 0 && state.activeView === 'downloads');
  $('#bulkCount').textContent = `${n} selected`;

  const chkAll = $('#chkAll');
  const visCount = state.visibleIds.length;
  const visChecked = state.visibleIds.filter(id => state.checkedIds.has(id)).length;
  chkAll.checked = visCount > 0 && visChecked === visCount;
  chkAll.indeterminate = visChecked > 0 && visChecked < visCount;
}

function renderDownloads(){
  renderSortHeaders();
  const q = state.searchQuery.trim().toLowerCase();
  const filtered = state.jobs.filter(j => {
    if(state.statusFilter === 'missing'){
      if(!(j.status === 'completed' && j.file_missing)) return false;
    } else if(state.statusFilter === 'completed'){
      if(!(j.status === 'completed' && !j.file_missing)) return false;
    } else if(state.statusFilter !== 'all' && j.status !== state.statusFilter){
      return false;
    }
    if(state.queueFilter && (j.queue || 'default') !== state.queueFilter) return false;
    if(q){
      const actor = j.meta && j.meta.actor ? j.meta.actor : '';
      const hay = `${j.filename||''} ${j.url||''} ${j.id} ${j.queue} ${j.category||''} ${actor}`.toLowerCase();
      if(!hay.includes(q)) return false;
    }
    return true;
  });
  const list = sortJobs(filtered);
  state.visibleIds = list.map(j => j.id);

  const emptyEl = $('#dlEmpty');
  const dlView = $('#view-downloads');
  if(dlView) dlView.classList.toggle('is-empty', !list.length);
  emptyEl.style.display = list.length ? 'none' : 'flex';
  if(!list.length){
    $('#dlEmptyMsg').textContent = state.jobs.length ? 'No downloads match this filter.' : 'Drag-and-drop URL or torrent file';
  }

  const tbody = $('#dlBody');
  const existing = new Map();
  for(const r of tbody.children){
    if(r.dataset && r.dataset.id) existing.set(r.dataset.id, r);
  }

  const keepIds = new Set(state.visibleIds);
  for(const [id, r] of existing){
    if(!keepIds.has(id)) r.remove();
  }
  const allIds = new Set(state.jobs.map(j => j.id));
  for(const id of state.visualPct.keys()){
    if(!allIds.has(id)) state.visualPct.delete(id);
  }

  list.forEach((j, idx) => {
    let row = existing.get(j.id);
    if(row) patchJobRow(row, j);
    else row = createJobRow(j);
    const atIdx = tbody.children[idx];
    if(atIdx !== row) tbody.insertBefore(row, atIdx || null);
  });
  syncBulkBar();
}

/* ═════════════ Right-Click / Overflow Row Context Menu ═════════════ */
function closeCtxMenu(){
  const m = $('#ctxMenu');
  m.classList.remove('open');
  m.setAttribute('aria-hidden', 'true');
  state.ctxJobId = null;
}

function openCtxMenu(jobId, x, y){
  const j = state.jobs.find(it => it.id === jobId);
  if(!j) return;
  closeMoreMenu();
  state.ctxJobId = jobId;
  const st = j.status;
  const isMissing = st === 'completed' && Boolean(j.file_missing);
  const pv = Number(j.priority) || 0;
  const items = [];

  items.push(`<div class="ctx-head">${esc(j.filename || j.url || j.id)}</div>`);
  if(st === 'active' || st === 'queued'){
    items.push(`<button class="pop-item" data-ctx="pause" type="button"><svg class="i"><use href="#i-pause"/></svg>Pause</button>`);
  } else if(st === 'paused'){
    items.push(`<button class="pop-item" data-ctx="resume" type="button"><svg class="i"><use href="#i-play"/></svg>Resume</button>`);
  } else if(st === 'failed' || st === 'canceled' || isMissing){
    items.push(`<button class="pop-item" data-ctx="retry" type="button"><svg class="i"><use href="#i-retry"/></svg>${isMissing ? 'Re-download' : 'Retry'}</button>`);
  }

  if(st === 'queued' || st === 'paused'){
    items.push(`<button class="pop-item" data-ctx="prioritize_now" type="button"><svg class="i" style="color:var(--amb-acc)"><use href="#i-prio-up"/></svg>Download First</button>`);
  }

  if(st !== 'completed'){
    items.push(`<div class="pop-sep"></div>`);
    items.push(`<div style="padding:2px 9px;font-size:10px;font-weight:700;opacity:.5;letter-spacing:.08em">PRIORITY</div>`);
    items.push(`<div class="ctx-prio-row">
      <button class="ctx-prio-btn ${pv < 0 ? 'active' : ''}" data-ctx="prio:-1" type="button">Low</button>
      <button class="ctx-prio-btn ${pv === 0 ? 'active' : ''}" data-ctx="prio:0" type="button">Normal</button>
      <button class="ctx-prio-btn ${pv > 0 ? 'active' : ''}" data-ctx="prio:1" type="button">High</button>
    </div>`);
  }

  items.push(`<div class="pop-sep"></div>`);
  items.push(`<button class="pop-item" data-ctx="inspect" type="button"><svg class="i"><use href="#i-info"/></svg>Inspect Details</button>`);
  if(st === 'completed' && !isMissing){
    items.push(`<button class="pop-item" data-ctx="verify" type="button"><svg class="i"><use href="#i-shield"/></svg>Verify Checksum</button>`);
  }
  items.push(`<button class="pop-item" data-ctx="copy" type="button"><svg class="i"><use href="#i-copy"/></svg>Copy Source URL</button>`);
  if(st === 'active' || st === 'queued' || st === 'paused'){
    items.push(`<button class="pop-item" data-ctx="cancel" type="button"><svg class="i"><use href="#i-stop"/></svg>Cancel</button>`);
  }
  items.push(`<div class="pop-sep"></div>`);
  items.push(`<button class="pop-item danger" data-ctx="delete" type="button"><svg class="i"><use href="#i-trash"/></svg>Remove / Purge…</button>`);

  const m = $('#ctxMenu');
  m.innerHTML = items.join('');
  m.classList.add('open');
  m.setAttribute('aria-hidden', 'false');
  const mw = m.offsetWidth || 220, mh = m.offsetHeight || 260;
  const px = Math.min(window.innerWidth - mw - 10, Math.max(10, x));
  const py = Math.min(window.innerHeight - mh - 10, Math.max(10, y));
  m.style.left = px + 'px';
  m.style.top = py + 'px';
}

$('#ctxMenu').addEventListener('click', async e => {
  const b = e.target.closest('[data-ctx]');
  if(!b || !state.ctxJobId) return;
  const id = state.ctxJobId;
  const act = b.dataset.ctx;
  closeCtxMenu();
  if(act === 'inspect'){ SFX.glide(); openInspector(id); }
  else if(act === 'copy'){ const j = state.jobs.find(x => x.id === id); if(j) copyText(j.url, 'URL'); }
  else if(act === 'verify'){ openInspector(id); setTimeout(() => $('#drVerifyBtn').click(), 120); }
  else if(act.startsWith('prio:')){
    const p = parseInt(act.split(':')[1], 10) || 0;
    try{
      await api('/api/priority', {id, priority: p});
      SFX.tap(640); toast(`Priority set to ${prioLabelFor(p)}`);
      await pollNow();
    }catch(err){ toast(err.message); }
  } else {
    jobAction(act, id);
  }
});

/* ═════════════ Secondary Views (Queues, Schedules, Events, Settings) ═════════════ */
function renderQueues(){
  const grid = $('#queueGrid');
  if(!state.queues.length){
    grid.innerHTML = '<div class="empty-state">No queues found.</div>';
    return;
  }
  grid.innerHTML = state.queues.map(q => {
    const items = state.jobs.filter(j => j.queue === q.name);
    const active = items.filter(j => j.status === 'active').length;
    const queued = items.filter(j => j.status === 'queued').length;
    const isDef = q.name === 'default';
    return `
      <div class="sub-card">
        <div class="sub-top">
          <div class="sub-title">${esc(q.name)}</div>
          <span class="origin-tag ${active ? 'human' : 'sys'}">${active} active · ${queued} queued</span>
        </div>
        <div class="sub-meta mono">
          <span>Items: <b>${items.length}</b></span>
          <span>Conc: <b>${esc(q.concurrency)}</b></span>
          <span>Prio: <b>${esc(q.priority)}</b></span>
          <span>Cap: <b>${q.speed_limit ? esc(fmtSpeed(q.speed_limit)) : 'Unlimited'}</b></span>
        </div>
        <div style="font-size:11.5px;opacity:.62;margin-top:8px" class="mono">
          Dir: ${esc(q.default_dir || 'Global default')}${q.on_success ? ' · on_success hook' : ''}${q.on_stop ? ' · on_stop hook' : ''}
        </div>
        <div class="sub-acts">
          <button class="glass c-surface tb-btn" style="height:29px;padding:0 10px;font-size:11.5px" data-qact="pause" data-qname="${esc(q.name)}" type="button">Pause Pool</button>
          <button class="glass c-emerald tb-btn" style="height:29px;padding:0 10px;font-size:11.5px" data-qact="resume" data-qname="${esc(q.name)}" type="button">Resume Pool</button>
          <button class="glass c-indigo tb-btn" style="height:29px;padding:0 10px;font-size:11.5px" data-qact="edit" data-qname="${esc(q.name)}" type="button">Edit</button>
          ${!isDef ? `<button class="glass c-coral tb-btn" style="height:29px;padding:0 10px;font-size:11.5px" data-qact="rm" data-qname="${esc(q.name)}" type="button">Delete</button>` : ''}
        </div>
      </div>`;
  }).join('');
}

function renderSchedules(){
  const grid = $('#schedGrid');
  $('#schedEmpty').style.display = state.schedules.length ? 'none' : 'flex';
  const dayNames = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  grid.innerHTML = state.schedules.map(s => {
    const timing = s.kind === 'interval'
      ? `Every ${s.interval_seconds}s`
      : (s.kind === 'weekly'
          ? `${(s.days && s.days.length ? s.days.map(d => dayNames[d] || d).join(',') : 'All days')} @ ${s.at || '00:00'}`
          : `${s.kind} @ ${s.at || '—'}`);
    const win = (s.start || s.stop) ? ` · Window ${s.start || '00:00'}–${s.stop || '23:59'}` : '';
    return `
      <div class="sub-card">
        <div class="sub-top">
          <div class="sub-title mono" style="font-size:13px">#${esc(s.id)}</div>
          <button type="button" class="switch ${s.enabled ? 'on' : ''}" data-stoggle="${esc(s.id)}" aria-label="Toggle schedule"></button>
        </div>
        <div class="mono" style="font-size:12px;color:var(--cya-acc);margin-bottom:6px">${esc(timing)} (${esc(s.tz || 'UTC')})</div>
        <div style="font-size:12.5px;opacity:.75;word-break:break-all">
          ${s.url ? `URL → ${esc(s.url)} (queue: ${esc(s.queue)})` : `Resume paused → target "${esc(s.target || 'default')}"`}${esc(win)}
        </div>
        <div class="sub-acts" style="justify-content:space-between;align-items:center">
          <span class="mono" style="font-size:11px;opacity:.55">Last: ${s.last_fired ? esc(fmtTs(s.last_fired)) : 'never'}</span>
          <button type="button" class="glass c-coral tb-btn" style="height:28px;padding:0 10px;font-size:11.5px" data-srm="${esc(s.id)}">Remove</button>
        </div>
      </div>`;
  }).join('');
}

function renderEventRowsHtml(list){
  if(!list.length) return '<div style="font-size:12.5px;opacity:.58;padding:12px 4px">No events recorded yet.</div>';
  return list.map(e => {
    const d = parseEvData(e.data);
    const detail = d.error ? `err=${d.error}` : (Object.keys(d).length ? JSON.stringify(d) : '');
    const t = (e.type || '').toLowerCase();
    let tagCls = 'human';
    if(t.includes('fail') || t.includes('error')) tagCls = 'err';
    else if(t.includes('complete')) tagCls = 'ok';
    else if(t.includes('cancel') || t.includes('pause') || t.includes('missing')) tagCls = 'warn';
    else if(t.includes('prio')) tagCls = 'prio';
    else if(t.startsWith('schedule')) tagCls = 'sys';
    return `
      <div class="event-row">
        <div class="ev-main">
          <span class="origin-tag ${tagCls}">${esc(e.type)}</span>
          ${e.job_id ? `<span class="mono" style="font-size:11px;opacity:.68">${esc(e.job_id.slice(0,8))}</span>` : ''}
          ${e.queue ? `<span class="cat-tag">${esc(e.queue)}</span>` : ''}
          ${detail ? `<span class="mono ev-detail">${esc(detail)}</span>` : ''}
        </div>
        <span class="mono ev-ts">${esc(fmtTs(e.time))}</span>
      </div>`;
  }).join('');
}

function renderEvents(){
  const list = state.events.filter(e => {
    const t = (e.type || '').toLowerCase();
    if(state.evFilter === 'job') return t.startsWith('job.');
    if(state.evFilter === 'schedule') return t.startsWith('schedule.');
    if(state.evFilter === 'error') return t.includes('fail') || t.includes('error');
    return true;
  });
  $('#evEmpty').style.display = list.length ? 'none' : 'flex';
  $('#eventList').innerHTML = list.length ? renderEventRowsHtml(list) : '';
}

function renderSettings(){
  const c = state.config;
  $('#concVal').textContent = state.stats.max_concurrent ?? c.max_concurrent ?? 4;
  $('#defConnVal').textContent = c.default_connections ?? 4;
  $('#defBackendSel').value = c.backend || 'auto';
  $('#backendAvailSub').textContent = `aria2c: ${c.aria2c_available ? 'ready' : 'missing'} · yt-dlp: ${c.ytdlp_available ? 'ready' : 'missing'}`;
  $('#defDirInput').value = c.download_dir || '';
  $('#swAutoCat').classList.toggle('on', !!c.auto_categorize);
  if($('#dupPolicySel')) $('#dupPolicySel').value = c.duplicate_policy || 'smart';
  if($('#proxyModeSel')){
    const pm = c.proxy_mode || 'system';
    $('#proxyModeSel').value = pm;
    $('#proxyUrlRow').style.display = pm === 'custom' ? 'flex' : 'none';
  }
  if($('#proxyUrlInput')) $('#proxyUrlInput').value = c.proxy_url || '';
  $('#swSpotlight').classList.toggle('on', state.spotlight);
  $('#swAudio').classList.toggle('on', SFX.isEnabled());
  $('#swConn').classList.toggle('on', state.polling);
  $('#daemonMetaLbl').textContent = `v${c.version || '-'} · db: ${c.db || '-'}`;

  const capVal = String(c.speed_limit || 0);
  const capSel = $('#globalCapSel');
  if([...capSel.options].some(o => o.value === capVal)){
    capSel.value = capVal;
  } else {
    const opt = document.createElement('option');
    opt.value = capVal; opt.textContent = fmtSpeed(c.speed_limit) + ' (custom)';
    capSel.appendChild(opt); capSel.value = capVal;
  }

  if(lastRotatedToken && $('#tokenInput')) $('#tokenInput').value = lastRotatedToken;
  renderMcpSnippet();
  renderDomainRules();
  renderStatusBarControls();
}

function renderMcpSnippet(){
  const dir = state.config.download_dir || '~/Downloads';
  const db = state.config.db || 'opendl.db';
  const obj = state.mcpMode === 'http'
    ? { mcpServers: { opendl: { command: 'opendl-mcp', args: ['--http', '--port', '8000', '--root', dir, '--db', db], env: { OPENDL_MCP_TOKEN: '<OPENDL_MCP_TOKEN>' } } } }
    : { mcpServers: { opendl: { command: 'opendl-mcp', args: ['--root', dir, '--db', db, '--protocol', 'legacy'] } } };
  $('#mcpSnippet').textContent = JSON.stringify(obj, null, 2);
}

function renderDomainRules(){
  const limits = state.config.domain_limits || {};
  const auths = state.config.domain_auth || {};
  const domains = [...new Set([...Object.keys(limits), ...Object.keys(auths)])].sort();
  const box = $('#domainRulesList');
  if(!domains.length){
    box.innerHTML = '<div style="font-size:12px;opacity:.55">No per-domain rate limits or auth credentials configured.</div>';
    return;
  }
  box.innerHTML = domains.map(dom => {
    const rate = limits[dom];
    const au = auths[dom] || {};
    const parts = [];
    if(rate) parts.push(`Cap ${fmtSpeed(rate)}`);
    if(au.username) parts.push(`User ${au.username}`);
    if(au.has_cookie) parts.push('Cookie');
    if(au.insecure_tls) parts.push('Insecure TLS');
    return `
      <div class="domain-row">
        <div style="min-width:0">
          <div class="mono" style="font-weight:700">${esc(dom)}</div>
          <div style="font-size:11px;opacity:.68">${esc(parts.join(' · ') || 'Configured')}</div>
        </div>
        <button type="button" class="ico-btn danger" data-domrm="${esc(dom)}" title="Remove rule"><svg class="i"><use href="#i-trash"/></svg></button>
      </div>`;
  }).join('');
}

function populateQueueSelects(){
  const names = state.queues.length ? state.queues.map(q => q.name) : ['default'];
  if(!names.includes('default')) names.unshift('default');
  const html = names.map(n => `<option value="${esc(n)}">${esc(n)}</option>`).join('');
  ['#optQueue', '#sQueue', '#drEditQueue'].forEach(sel => {
    const el = $(sel); if(!el) return;
    const prev = el.value;
    el.innerHTML = html;
    if(names.includes(prev)) el.value = prev;
  });
  const bulkSel = $('#bulkQueueSel');
  if(bulkSel){
    bulkSel.innerHTML = '<option value="">Move to queue…</option>' + html;
  }
}

/* ═════════════ Navigation & Overflow Menu ═════════════ */
function closeMoreMenu(){
  $('#moreMenu').classList.remove('open');
  $('#moreMenuBtn').setAttribute('aria-expanded', 'false');
}

function navigate(view, filter=null){
  state.activeView = view;
  if(filter !== null){ state.statusFilter = filter; state.lastCheckedIdx = null; }
  closeMoreMenu();
  closeCtxMenu();
  $$('.nav-item, #navSettingsBtn').forEach(b => {
    const isMatch = b.dataset.nav === view && (view !== 'downloads' || b.dataset.filter === state.statusFilter);
    b.classList.toggle('active', isMatch);
  });
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + view));
  $('#tbDlGroup').style.display = view === 'downloads' ? 'flex' : 'none';
  setMobileMenu(false);
  updateHeaderMeta();
  syncBulkBar();
  if(view === 'downloads'){ renderDownloads(); ensureWaveLoop(); }
  else if(view === 'queues') refreshQueues();
  else if(view === 'schedules') refreshSchedules();
  else if(view === 'events') refreshEvents();
  else if(view === 'settings') refreshConfig();
}

$$('.nav-item, #navSettingsBtn').forEach(b => b.addEventListener('click', () => {
  SFX.tap(580);
  navigate(b.dataset.nav, b.dataset.filter || null);
}));

$('#sbQueueFilterList').addEventListener('click', e => {
  const b = e.target.closest('[data-qfilter]'); if(!b) return;
  const q = b.dataset.qfilter;
  state.queueFilter = state.queueFilter === q ? '' : q;
  state.lastCheckedIdx = null;
  SFX.tap(600);
  navigate('downloads', state.statusFilter);
  renderSidebarQueueFilters();
});

$('#activeQueueChip').addEventListener('click', () => {
  state.queueFilter = '';
  SFX.tap(520);
  renderSidebarQueueFilters();
  updateHeaderMeta();
  renderDownloads();
});

$('#missingAlertBtn').addEventListener('click', () => {
  SFX.tap(600);
  navigate('downloads', 'missing');
});

$('#moreMenuBtn').addEventListener('click', e => {
  e.stopPropagation();
  closeCtxMenu();
  const open = $('#moreMenu').classList.toggle('open');
  $('#moreMenuBtn').setAttribute('aria-expanded', open ? 'true' : 'false');
  SFX.tap(580);
});

document.addEventListener('click', e => {
  if(!e.target.closest('#moreMenuAnchor')) closeMoreMenu();
  if(!e.target.closest('#ctxMenu') && !e.target.closest('[data-act="ctx"]')) closeCtxMenu();
});

function setMobileMenu(open){
  $('#sidebar').classList.toggle('mobile-open', !!open);
  if($('#mobileScrim')) $('#mobileScrim').classList.toggle('open', !!open);
}
function toggleSidebarCollapse(){
  const collapsed = document.body.classList.toggle('sb-collapsed');
  localStorage.setItem('opendl_sb_collapsed', collapsed ? '1' : '0');
  SFX.tap(collapsed ? 500 : 640);
}
if(localStorage.getItem('opendl_sb_collapsed') === '1') document.body.classList.add('sb-collapsed');
$('#brandLogoBtn').addEventListener('click', toggleSidebarCollapse);
$('#mobileMenuBtn').addEventListener('click', () => { SFX.tap(540); setMobileMenu(!$('#sidebar').classList.contains('mobile-open')); });
if($('#mobileScrim')) $('#mobileScrim').addEventListener('click', () => setMobileMenu(false));
if($('#mobileSbCloseBtn')) $('#mobileSbCloseBtn').addEventListener('click', () => { SFX.tap(480); setMobileMenu(false); });

/* ═════════════ Zero-Friction Add Modal (Paste, Drag-Drop, Probe & Duplicate Check) ═════════════ */
let addProbeTimer = null;
let addDupTimer = null;
let addUserEditedFn = false;
let addKnownSize = 0;
let addFreeDisk = 0;
let addDupInfo = { exists: false };
let addDupMode = '';

function syncAddAdvLabel(){
  const open = $('#addAdvPane').classList.contains('open');
  const suffix = state.addMode === 'batch'
    ? 'Advanced Options (queue, priority, connections, backend…)'
    : 'Advanced Options (queue, priority, connections, backend, checksum…)';
  $('#toggleAddAdvBtn').textContent = (open ? '▴ ' : '▸ ') + suffix;
}
function renderAddSizeLine(){
  const el = $('#addSizeInfo');
  if(!el) return;
  if(state.addMode === 'batch'){
    el.textContent = addFreeDisk > 0 ? `Disk space: ${humanBytes(addFreeDisk)}` : '';
    el.classList.remove('low');
    return;
  }
  const sPart = addKnownSize > 0 ? humanBytes(addKnownSize) : '';
  const dPart = addFreeDisk > 0 ? `Disk space: ${humanBytes(addFreeDisk)}` : '';
  if(sPart && dPart) el.textContent = `Size: ${sPart} (${dPart})`;
  else if(sPart) el.textContent = `Size: ${sPart}`;
  else el.textContent = dPart;
  el.classList.toggle('low', addKnownSize > 0 && addFreeDisk > 0 && addKnownSize > addFreeDisk);
}
function updateAddPrimaryLabel(){
  const lbl = $('#confirmAddLbl');
  if(!lbl) return;
  if(state.addMode === 'batch' || !addDupInfo || !addDupInfo.exists){
    lbl.textContent = 'Download';
    return;
  }
  if(addDupMode === 'resume') lbl.textContent = 'Resume';
  else if(addDupMode === 'overwrite') lbl.textContent = 'Overwrite';
  else if(addDupMode === 'rename') lbl.textContent = 'Download copy';
  else if(addDupMode === 'inspect') lbl.textContent = 'View Transfer';
  else lbl.textContent = 'Download';
}
function renderAddDupBanner(){
  const box = $('#addDupBanner');
  const acts = $('#addDupActions');
  if(!box || !acts) return;
  acts.textContent = '';
  if(state.addMode !== 'single' || !addDupInfo || !addDupInfo.exists){
    addDupMode = '';
    box.style.display = 'none';
    updateAddPrimaryLabel();
    return;
  }
  const kind = addDupInfo.kind || 'file_exists';
  const fn = addDupInfo.filename || $('#optFilename').value.trim() || 'This file';
  const sug = addDupInfo.suggested_name || '';
  const exSize = Number(addDupInfo.existing_size || 0);
  const sizeStr = exSize > 0 ? ` (${humanBytes(exSize)})` : '';
  if(kind === 'active'){
    $('#addDupTitle').textContent = 'Already downloading';
    $('#addDupSub').textContent = `${fn} is already ${addDupInfo.status || 'in progress'}${addDupInfo.progress ? ` (${Math.round(addDupInfo.progress)}%)` : ''}.`;
    if(!['inspect', 'rename'].includes(addDupMode)) addDupMode = 'inspect';
  } else if(kind === 'incomplete'){
    $('#addDupTitle').textContent = 'Incomplete download exists';
    $('#addDupSub').textContent = `${fn} was ${addDupInfo.status || 'paused'}${addDupInfo.progress ? ` at ${Math.round(addDupInfo.progress)}%` : ''}.`;
    if(!['resume', 'overwrite', 'rename'].includes(addDupMode)) addDupMode = 'resume';
  } else {
    $('#addDupTitle').textContent = 'File already exists';
    $('#addDupSub').textContent = `${fn}${sizeStr} already exists in this folder.`;
    if(!['rename', 'overwrite'].includes(addDupMode)) addDupMode = 'rename';
  }
  const addPill = (mode, label) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = addDupMode === mode ? 'add-dup-pill selected' : 'add-dup-pill';
    b.textContent = label;
    b.addEventListener('click', () => { addDupMode = mode; renderAddDupBanner(); });
    acts.appendChild(b);
  };
  if(kind === 'active'){
    addPill('inspect', 'View Transfer');
    addPill('rename', sug ? `Save as "${sug}"` : 'Download copy');
  } else if(kind === 'incomplete'){
    addPill('resume', 'Resume existing');
    addPill('overwrite', 'Overwrite');
    addPill('rename', sug ? `Save as "${sug}"` : 'Save as copy');
  } else {
    addPill('rename', sug ? `Save as "${sug}"` : 'Save as copy');
    addPill('overwrite', 'Overwrite');
  }
  if(addDupInfo.existing_path || addDupInfo.job_id){
    const showBtn = document.createElement('button');
    showBtn.type = 'button';
    showBtn.className = 'add-dup-pill';
    showBtn.textContent = 'Show file';
    showBtn.addEventListener('click', () => {
      api('/api/open_folder', { id: addDupInfo.job_id || '', path: addDupInfo.existing_path || '' }).catch(()=>{});
    });
    acts.appendChild(showBtn);
  }
  box.style.display = 'flex';
  updateAddPrimaryLabel();
}
async function refreshAddDiskFree(){
  try{
    const r = await api('/api/disk_free', { path: $('#optDir').value.trim() || '' });
    if(r && r.ok && Number(r.free_disk_bytes) > 0){
      addFreeDisk = Number(r.free_disk_bytes);
      renderAddSizeLine();
    }
  }catch(_){}
}
function scheduleAddDupCheck(){
  clearTimeout(addDupTimer);
  if(state.addMode !== 'single') return;
  addDupTimer = setTimeout(async () => {
    const url = $('#urlInput').value.trim();
    const destDir = $('#optDir').value.trim();
    const fn = $('#optFilename').value.trim();
    if(!url && !fn){
      addDupInfo = { exists: false };
      renderAddDupBanner();
      return;
    }
    try{
      const r = await api('/api/check_duplicate', { url, dest_dir: destDir, filename: fn });
      if(r && r.ok && r.data){
        addDupInfo = r.data;
        renderAddDupBanner();
      }
    }catch(_){}
  }, 220);
}
function scheduleAddProbe(){
  clearTimeout(addProbeTimer);
  if(state.addMode !== 'single') return;
  const rawUrl = $('#urlInput').value.trim();
  if(!/^https?:\/\//i.test(rawUrl)){
    addKnownSize = 0;
    renderAddSizeLine();
    scheduleAddDupCheck();
    return;
  }
  addProbeTimer = setTimeout(async () => {
    if($('#urlInput').value.trim() !== rawUrl) return;
    try{
      const r = await api('/api/probe', {
        url: rawUrl,
        dest_dir: $('#optDir').value.trim(),
        filename: $('#optFilename').value.trim(),
      });
      if($('#urlInput').value.trim() !== rawUrl) return;
      if(r && r.ok && r.data){
        if(r.data.filename && !addUserEditedFn) $('#optFilename').value = r.data.filename;
        if(Number(r.data.size) > 0) addKnownSize = Number(r.data.size);
        if(Number(r.data.free_disk_bytes) > 0) addFreeDisk = Number(r.data.free_disk_bytes);
        if(r.data.duplicate){
          addDupInfo = r.data.duplicate;
          renderAddDupBanner();
        }
        renderAddSizeLine();
      }
    }catch(_){
      scheduleAddDupCheck();
    }
  }, 320);
}

function setAddMode(mode){
  state.addMode = mode;
  $$('#addModal .seg-tab').forEach(x => x.classList.toggle('active', x.dataset.addmode === mode));
  $('#addSinglePane').style.display = mode === 'single' ? 'block' : 'none';
  $('#addBatchPane').style.display = mode === 'batch' ? 'block' : 'none';
  $$('#addModal .single-only-field').forEach(el => { el.style.display = mode === 'single' ? '' : 'none'; });
  renderAddDupBanner();
  renderAddSizeLine();
  syncAddAdvLabel();
}

function openAddModal(prefillUrls=null, opts={}){
  SFX.tap(640);
  populateQueueSelects();
  addUserEditedFn = false;
  addKnownSize = 0;
  addDupInfo = { exists: false };
  addDupMode = '';
  $('#optDir').value = state.config.download_dir || '';
  $('#optSegs').value = String(state.config.default_connections || 4);
  $('#optFilename').value = opts.filename || '';
  if($('#optPaused')) $('#optPaused').checked = false;
  if(Array.isArray(prefillUrls) && prefillUrls.length){
    if(prefillUrls.length === 1){
      setAddMode('single');
      $('#urlInput').value = prefillUrls[0];
    } else {
      setAddMode('batch');
      $('#batchArea').value = prefillUrls.join('\n');
    }
  } else {
    renderAddDupBanner();
  }
  $('#addModal').classList.add('open');
  refreshAddDiskFree();
  if(state.addMode === 'single' && $('#urlInput').value.trim()){
    scheduleAddProbe();
  }
  setTimeout(() => (state.addMode === 'single' ? $('#urlInput') : $('#batchArea')).focus(), 100);
}
function closeModal(id){ $('#' + id).classList.remove('open'); }
$('#openAddBtn').addEventListener('click', () => openAddModal());
$('#emptyAddBtn').addEventListener('click', () => openAddModal());
$$('[data-close]').forEach(b => b.addEventListener('click', () => closeModal(b.dataset.close)));
$$('.modal-wrap').forEach(wrap => wrap.addEventListener('pointerdown', e => {
  if(e.target === wrap) wrap.classList.remove('open');
}));

$$('#addModal .seg-tab').forEach(t => t.addEventListener('click', () => {
  SFX.tap(600);
  setAddMode(t.dataset.addmode);
}));

$('#toggleAddAdvBtn').addEventListener('click', () => {
  SFX.tap(560);
  $('#addAdvPane').classList.toggle('open');
  syncAddAdvLabel();
});
if($('#addBrowseBtn')){
  $('#addBrowseBtn').addEventListener('click', async () => {
    SFX.tap(580);
    try{
      const r = await api('/api/pick_folder', { initial_dir: $('#optDir').value.trim() || '' });
      if(r && r.ok && r.path){
        $('#optDir').value = r.path;
        if(Number(r.free_disk_bytes) > 0){
          addFreeDisk = Number(r.free_disk_bytes);
          renderAddSizeLine();
        }
        scheduleAddDupCheck();
      }
    }catch(e){ toast(e.message || 'Could not open folder picker'); }
  });
}
$('#urlInput').addEventListener('input', () => { addUserEditedFn = false; scheduleAddProbe(); });
$('#optFilename').addEventListener('input', () => { addUserEditedFn = true; scheduleAddDupCheck(); });
$('#optDir').addEventListener('change', () => { refreshAddDiskFree(); scheduleAddDupCheck(); });

async function submitAddDownload(){
  if(state.addMode === 'single' && addDupInfo && addDupInfo.exists && addDupMode === 'inspect'){
    closeModal('addModal');
    navigate('downloads', 'all');
    if(addDupInfo.job_id) openInspector(addDupInfo.job_id);
    return;
  }
  const urls = state.addMode === 'single'
    ? ($('#urlInput').value.trim() ? [$('#urlInput').value.trim()] : [])
    : $('#batchArea').value.split(/\r?\n/).map(s=>s.trim()).filter(s => s && !s.startsWith('#'));
  if(!urls.length){ toast('Enter at least one URL'); return; }

  const advDup = ($('#optOnDup') && $('#optOnDup').value) || 'policy';
  const effDup = (state.addMode === 'single' && addDupInfo && addDupInfo.exists && addDupMode)
    ? addDupMode
    : (state.addMode === 'single' && advDup === 'policy' ? 'rename' : advDup);

  const payload = {
    urls,
    queue: $('#optQueue').value || 'default',
    connections: Math.max(1, parseInt($('#optSegs').value, 10) || 4),
    speed_limit: Math.max(0, parseInt($('#optLimit').value, 10) || 0),
    on_duplicate: effDup,
    paused: Boolean($('#optPaused') && $('#optPaused').checked),
    meta: {origin:'human', actor:'web-ui'}
  };
  const out = $('#optDir').value.trim();
  if(out && out !== state.config.download_dir) payload.output = out;
  const fn = $('#optFilename').value.trim(); if(fn && urls.length === 1) payload.filename = fn;
  const bk = $('#optBackend').value; if(bk) payload.backend = bk;
  const pr = parseInt($('#optPriority').value, 10); if(!isNaN(pr) && pr !== 0) payload.priority = pr;
  const cat = $('#optCategory').value.trim(); if(cat) payload.category = cat;
  const cs = $('#optChecksum').value.trim();
  if(cs){ payload.checksum = cs; payload.checksum_type = $('#optCsumType').value; }
  const mir = $('#optMirrors').value.split(',').map(s=>s.trim()).filter(Boolean);
  if(mir.length) payload.mirrors = mir;
  const wh = $('#optWebhook').value.trim(); if(wh) payload.webhook = wh;
  if($('#optExtract').checked) payload.extract = true;

  try{
    const res = await api('/api/add', payload);
    if(!res.ok){ toast(res.error || 'Failed to add download'); return; }
    $('#urlInput').value = '';
    $('#batchArea').value = '';
    $('#optFilename').value = '';
    $('#optChecksum').value = '';
    $('#optPriority').value = '0';
    if($('#optPaused')) $('#optPaused').checked = false;
    SFX.chime();
    closeModal('addModal');
    navigate('downloads', 'all');
    await pollNow();
    const items = res.data || [];
    const added = items[0];
    let msg;
    if(items.length > 1){
      const nRes = items.filter(x => x.duplicate && (x.duplicate_action === 'resumed' || x.duplicate_action === 'resumed_existing')).length;
      const nSkip = items.filter(x => x.duplicate && x.duplicate_action !== 'resumed' && x.duplicate_action !== 'resumed_existing').length;
      const nNew = items.length - nRes - nSkip;
      const parts = [];
      if(nNew) parts.push(`queued ${nNew}`);
      if(nRes) parts.push(`resumed ${nRes}`);
      if(nSkip) parts.push(`skipped ${nSkip}`);
      msg = parts.join(', ') || `Added ${items.length} downloads`;
    } else if(added && added.duplicate){
      const act = added.duplicate_action || '';
      const lbl = added.filename || added.id;
      if(act === 'resumed' || act === 'resumed_existing') msg = `Resuming existing: ${lbl}`;
      else if(act === 'existing_active' || act === 'existing_queued') msg = `Already in queue: ${lbl}`;
      else msg = `Already exists: ${lbl}`;
    } else {
      msg = `Queued ${added ? (added.filename || added.id) : 'download'}`;
    }
    toast(msg);
  }catch(e){ toast(e.message); }
}
$('#confirmAddBtn').addEventListener('click', submitAddDownload);
$('#urlInput').addEventListener('keydown', e => { if(e.key === 'Enter'){ e.preventDefault(); submitAddDownload(); } });

function arrayBufferToBase64(buf){
  const bytes = new Uint8Array(buf);
  let bin = '';
  for(let i = 0; i < bytes.length; i += 0x8000){
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

/* Global Paste (Ctrl+V anywhere) & Full-Viewport Drag-and-Drop */
document.addEventListener('paste', e => {
  const tag = document.activeElement ? document.activeElement.tagName : '';
  if(tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if($('.modal-wrap.open')) return;
  const text = (e.clipboardData || window.clipboardData)?.getData('text') || '';
  const urls = extractUrlsFromText(text);
  if(urls.length){
    e.preventDefault();
    openAddModal(urls);
    toast(`Detected ${urls.length} link(s) from clipboard`);
  }
});

let dragDepth = 0;
document.addEventListener('dragenter', e => {
  e.preventDefault();
  dragDepth++;
  $('#dropOverlay').classList.add('show');
});
document.addEventListener('dragover', e => {
  e.preventDefault();
  if(e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
});
document.addEventListener('dragleave', e => {
  e.preventDefault();
  dragDepth = Math.max(0, dragDepth - 1);
  if(dragDepth === 0) $('#dropOverlay').classList.remove('show');
});
window.addEventListener('blur', () => {
  dragDepth = 0;
  $('#dropOverlay').classList.remove('show');
});
document.addEventListener('drop', async e => {
  e.preventDefault();
  dragDepth = 0;
  $('#dropOverlay').classList.remove('show');
  const dt = e.dataTransfer;
  if(!dt) return;
  if(dt.files && dt.files.length){
    const file = dt.files[0];
    if(/\.torrent$/i.test(file.name)){
      if(file.size > 512 * 1024){ toast('Torrent file too large (max 512 KB)'); return; }
      try{
        const b64 = arrayBufferToBase64(await file.arrayBuffer());
        const staged = await api('/api/stage_torrent', { filename: file.name, data_b64: b64 });
        if(staged && staged.ok && staged.path){
          openAddModal([staged.path], { filename: staged.filename || file.name });
          toast(`Loaded torrent: ${file.name}`);
          return;
        }
        toast((staged && staged.error) || 'Could not stage .torrent file');
        return;
      }catch(err){
        toast(err.message || 'Could not stage .torrent file');
        return;
      }
    }
    if(file.size <= 1024 * 1024){
      try{
        const content = await file.text();
        const urls = extractUrlsFromText(content);
        if(urls.length){
          openAddModal(urls);
          toast(`Loaded ${urls.length} URL(s) from ${file.name}`);
          return;
        }
      }catch(_){}
    }
  }
  const raw = dt.getData('text/uri-list') || dt.getData('text/plain') || '';
  const urls = extractUrlsFromText(raw);
  if(urls.length){
    openAddModal(urls);
    toast(`Ready to download ${urls.length} link(s)`);
  }
});

/* ═════════════ FDM-Style Sea Glass Bottom Inspector Dock ═════════════ */
function setInspectorTab(tab){
  const valid = ['overview','progress','connections','events'];
  const next = valid.includes(tab) ? tab : 'progress';
  state.drTab = next;
  localStorage.setItem('opendl_dock_tab', next);
  $$('#drTabs .dock-tab').forEach(b => b.classList.toggle('active', b.dataset.drtab === next));
  $('#drOverviewPane').classList.toggle('active', next === 'overview');
  $('#dockProgPane').classList.toggle('active', next === 'progress');
  $('#dockConnsPane').classList.toggle('active', next === 'connections');
  $('#drEventsPane').classList.toggle('active', next === 'events');
  if(next === 'events') renderInspectorEvents();
  if(next === 'progress' && window.OpenDLDock){
    window.OpenDLDock.syncProgView();
    if(state.selectedDetail) window.OpenDLDock.renderProgressTab(state.selectedDetail);
  }
  if(next === 'connections' && window.OpenDLDock && state.selectedDetail){
    window.OpenDLDock.renderConnectionsTab(state.selectedDetail);
  }
}
window._opendlSetInspectorTab = setInspectorTab;
window._opendlRenderInspectorEvents = () => renderInspectorEvents();
window._opendlToast = (m) => toast(m);

$$('#drTabs .dock-tab').forEach(b => b.addEventListener('click', () => {
  SFX.tap(580);
  setInspectorTab(b.dataset.drtab);
}));

function renderInspectorEvents(){
  if(!state.selectedId) return;
  const evs = state.events.filter(e => e.job_id === state.selectedId);
  const errCount = evs.filter(e => /fail|error|quarantine/i.test(e.type || '')).length;
  const evBadge = $('#dockEvBadge');
  if(evBadge){
    evBadge.textContent = String(errCount);
    evBadge.classList.toggle('err', errCount > 0);
    evBadge.style.display = errCount > 0 ? 'inline-block' : 'none';
  }
  $('#drEventList').innerHTML = renderEventRowsHtml(evs);
}

function renderInspectorData(j){
  if(!j) return;
  const title = j.filename || j.url || j.id;
  if($('#drTitle').textContent !== title){ $('#drTitle').textContent = title; $('#drTitle').title = title; }
  $('#drSubId').textContent = `INSPECTOR · ${(j.id || '').slice(0, 8)}`;

  const st = j.status;
  const isMissing = st === 'completed' && Boolean(j.file_missing);
  const tr = j.transfer || {};
  const actC = Number(tr.active_connections || 0);
  const maxC = Number(tr.max_connections || j.connections || 1);
  const isStream = (st === 'active' && !(Number(j.total) > 0));

  // Header live telemetry readout + connection badge (show badge only when active)
  const connBadge = $('#dockConnsBadge');
  if(connBadge){
    const showBadge = st === 'active' || actC > 0;
    connBadge.style.display = showBadge ? 'inline-block' : 'none';
    connBadge.textContent = st === 'active' ? `${actC}/${maxC}` : String(actC);
  }
  const liveMeta = $('#dockLiveMeta');
  if(liveMeta){
    if(st === 'active'){
      const pctPart = isStream ? 'Streaming' : `${(Number(j.progress) || 0).toFixed(1)}%`;
      const sizePart = `${fmtBytes(j.downloaded)} / ${j.total ? fmtBytes(j.total) : '?'}`;
      const spdPart = j.speed > 0 ? ` · ${fmtSpeed(j.speed)}` : '';
      liveMeta.textContent = `${pctPart} · ${sizePart}${spdPart}`;
      liveMeta.style.color = 'var(--cya-acc)';
    } else if(st === 'completed'){
      liveMeta.textContent = isMissing ? 'Missing on disk' : `Completed · ${fmtBytes(j.total || j.downloaded)}`;
      liveMeta.style.color = isMissing ? 'var(--amb-acc)' : 'var(--eme-acc)';
    } else if(st === 'failed'){
      liveMeta.textContent = 'Failed';
      liveMeta.style.color = 'var(--cor-acc)';
    } else {
      liveMeta.textContent = `${st} · ${fmtBytes(j.downloaded)}${j.total ? ' / ' + fmtBytes(j.total) : ''}`;
      liveMeta.style.color = '';
    }
  }

  // Render Progress & Connections tabs via Sea Glass Dock controller
  if(window.OpenDLDock){
    window.OpenDLDock.renderProgressTab(j);
    window.OpenDLDock.renderConnectionsTab(j);
    window.OpenDLDock.renderSmartAlert(j, isMissing);
  }

  // Concise Overview metadata (no duplication of dock header stats)
  const kvRows = [];
  if(st === 'active'){
    kvRows.push(['Speed / ETA', `${fmtSpeed(j.speed)}${fmtEta(j) ? ' · ETA ' + fmtEta(j) : ''}`]);
    const engParts = [...new Set([j.backend, j.protocol].filter(Boolean))];
    kvRows.push(['Engine', `${engParts.join(' · ')} · ${actC}/${maxC} conns`]);
  } else if(st === 'completed'){
    if(j.finished) kvRows.push(['Completed', fmtDateTs(j.finished)]);
    const perf = [j.duration ? fmtDur(j.duration) : '', j.avg_speed ? fmtSpeed(j.avg_speed) : ''].filter(Boolean).join(' · ');
    if(perf) kvRows.push(['Duration / Avg', perf]);
  } else if(st === 'failed'){
    const qinfo = j.meta && typeof j.meta === 'object' ? j.meta.quarantine : null;
    if(qinfo && qinfo.path) kvRows.push(['Quarantined', qinfo.path]);
    if(j.retry_count) kvRows.push(['Retries', String(j.retry_count)]);
  }
  if(j.speed_limit) kvRows.push(['Speed Cap', fmtSpeed(j.speed_limit)]);
  if(j.checksum) kvRows.push(['Checksum', `${j.checksum_type}: ${j.checksum}`]);
  if(j.dest) kvRows.push(['Save Path', j.dest]);
  kvRows.push(['URL', j.url]);

  $('#drMeta').innerHTML = kvRows.map(([k, v]) => {
    return `<div class="kv"><span>${esc(k)}</span><span class="mono">${esc(v)}</span></div>`;
  }).join('');

  // Show quick controls only for non-completed jobs
  $('#drControlsBox').style.display = st === 'completed' ? 'none' : 'block';
  const pv = Number(j.priority) || 0;
  const prioNorm = pv > 0 ? 1 : (pv < 0 ? -1 : 0);
  $$('#drPrioGroup .seg-fbtn').forEach(b => b.classList.toggle('active', parseInt(b.dataset.drprio, 10) === prioNorm));

  const capKB = j.speed_limit ? Math.round(j.speed_limit / KB) : 0;
  $$('[data-drcap]').forEach(b => b.classList.toggle('on', parseInt(b.dataset.drcap, 10) === capKB));

  const dockEl = $('#bottomDock');
  if(dockEl.dataset.jobId !== j.id){
    dockEl.dataset.jobId = j.id;
    $('#drLimitKB').value = capKB;
    populateQueueSelects();
    $('#drEditQueue').value = j.queue || 'default';
    $('#drChecksumBox').style.display = 'none';
    if(window.OpenDLDock) window.OpenDLDock.resetHighlight();
  }

  const toggleBtn = $('#drToggleBtn');
  if(st === 'active' || st === 'queued'){
    toggleBtn.style.display = 'inline-flex'; toggleBtn.textContent = 'Pause';
  } else if(st === 'paused'){
    toggleBtn.style.display = 'inline-flex'; toggleBtn.textContent = 'Resume';
  } else {
    toggleBtn.style.display = 'none';
  }
  $('#drPrioNowBtn').style.display = (st === 'queued' || st === 'paused') ? 'inline-flex' : 'none';
  const updBtn = $('#drUpdateLinkBtn');
  if(updBtn) updBtn.style.display = (st === 'failed' || st === 'paused') ? 'inline-flex' : 'none';
  const retryBtn = $('#drRetryBtn');
  retryBtn.style.display = (st === 'failed' || st === 'canceled' || isMissing) ? 'inline-flex' : 'none';
  retryBtn.textContent = isMissing ? 'Re-download' : 'Retry';
  $('#drVerifyBtn').style.display = (st === 'completed' && !isMissing) ? 'inline-flex' : 'none';
  $('#drCancelBtn').style.display = (st === 'active' || st === 'queued' || st === 'paused') ? 'inline-flex' : 'none';

  if(state.drTab === 'events') renderInspectorEvents();
}

async function fetchInspectorDetail(id){
  try{
    const res = await api('/api/jobs/' + encodeURIComponent(id));
    if(res.ok && res.data && state.selectedId === id){
      state.selectedDetail = res.data;
      renderInspectorData(res.data);
    }
  }catch(_){}
}

async function openInspector(id){
  state.selectedId = id;
  setInspectorTab(state.drTab || 'progress');
  const dock = $('#bottomDock');
  dock.classList.add('open');
  dock.setAttribute('aria-hidden', 'false');
  $('#drawerBg').classList.add('open');
  const j = state.jobs.find(x => x.id === id) || state.selectedDetail;
  if(j) renderInspectorData(j);
  renderDownloads();
  if(window.OpenDLDock) requestAnimationFrame(() => window.OpenDLDock.onResize());
  await Promise.all([fetchInspectorDetail(id), refreshEvents()]);
}

function closeInspector(){
  state.selectedId = null;
  state.selectedDetail = null;
  const dock = $('#bottomDock');
  delete dock.dataset.jobId;
  dock.classList.remove('open');
  dock.setAttribute('aria-hidden', 'true');
  $('#drawerBg').classList.remove('open');
  renderDownloads();
}

/* Update Expired Link Modal */
function openRefreshUrlModal(){
  const j = state.selectedDetail || state.jobs.find(x => x.id === state.selectedId);
  if(!j) return;
  $('#refreshUrlName').textContent = j.filename || j.id;
  $('#refreshUrlInput').value = j.url || '';
  openModal('refreshUrlModal');
  setTimeout(() => { $('#refreshUrlInput').focus(); $('#refreshUrlInput').select(); }, 60);
}
if($('#drUpdateLinkBtn')) $('#drUpdateLinkBtn').addEventListener('click', openRefreshUrlModal);
if($('#refreshUrlForm')) $('#refreshUrlForm').addEventListener('submit', async e => {
  e.preventDefault();
  const newUrl = ($('#refreshUrlInput').value || '').trim();
  if(!state.selectedId || !newUrl) return;
  try{
    const r = await api('/api/refresh', {id: state.selectedId, url: newUrl});
    if(r && r.ok){
      closeModal('refreshUrlModal');
      SFX.chime();
      toast('URL updated — resuming with existing partial data');
      await pollNow();
      await fetchInspectorDetail(state.selectedId);
    } else {
      toast((r && r.error) || 'Failed to update URL');
    }
  }catch(err){ toast(err.message || 'Failed to update URL'); }
});

/* Smart Error Diagnostic Action Buttons inside #drAlert */
if($('#drAlert')) $('#drAlert').addEventListener('click', e => {
  const btn = e.target.closest('[data-diag-act]');
  if(!btn || !state.selectedId) return;
  const act = btn.dataset.diagAct;
  if(act === 'update_url') openRefreshUrlModal();
  else if(act === 'open_settings'){ SFX.tap(580); navigate('settings'); }
  else if(act === 'retry') jobAction('retry', state.selectedId);
});

/* Settings -> Orphaned Temp Files Scanner & Cleaner */
async function scanOrphans(){
  const sub = $('#orphansSub'), cleanBtn = $('#cleanOrphansBtn');
  if(!sub) return;
  sub.textContent = 'Scanning download folder…';
  try{
    const r = await api('/api/orphans');
    if(r && r.ok && r.data){
      const cnt = r.data.count || 0;
      const tot = r.data.total_bytes || 0;
      if(cnt === 0){
        sub.textContent = 'Clean — no orphaned temp files found.';
        if(cleanBtn) cleanBtn.style.display = 'none';
      } else {
        sub.textContent = `Found ${cnt} orphaned temp file(s) using ${fmtBytes(tot)}.`;
        if(cleanBtn) cleanBtn.style.display = 'inline-flex';
      }
    }
  }catch(err){ sub.textContent = err.message || 'Scan failed'; }
}
if($('#scanOrphansBtn')) $('#scanOrphansBtn').addEventListener('click', () => { SFX.tap(580); scanOrphans(); });
if($('#cleanOrphansBtn')) $('#cleanOrphansBtn').addEventListener('click', async () => {
  try{
    const r = await api('/api/orphans/cleanup', {});
    if(r && r.ok){
      SFX.chime();
      toast(`Cleaned ${r.removed || 0} orphaned file(s) (${fmtBytes(r.reclaimed_bytes || 0)} reclaimed)`);
      scanOrphans();
    }
  }catch(err){ toast(err.message || 'Cleanup failed'); }
});
$('#drClose').addEventListener('click', closeInspector);
$('#drawerBg').addEventListener('click', closeInspector);

/* Instant Auto-Save Controls inside Inspector */
$('#drPrioGroup').addEventListener('click', async e => {
  const b = e.target.closest('[data-drprio]');
  if(!b || !state.selectedId) return;
  const p = parseInt(b.dataset.drprio, 10) || 0;
  try{
    await api('/api/priority', {id: state.selectedId, priority: p});
    SFX.tap(640); toast(`Priority: ${prioLabelFor(p)}`);
    await pollNow();
    await fetchInspectorDetail(state.selectedId);
  }catch(err){ toast(err.message); }
});

$('#drEditQueue').addEventListener('change', async e => {
  if(!state.selectedId) return;
  const q = e.target.value;
  try{
    await api('/api/job_edit', {id: state.selectedId, queue: q});
    SFX.tap(640); toast(`Moved to queue "${q}"`);
    await pollNow();
    await fetchInspectorDetail(state.selectedId);
  }catch(err){ toast(err.message); }
});

async function applyInspectorLimitKB(kb){
  if(!state.selectedId) return;
  const val = Math.max(0, parseInt(kb, 10) || 0);
  $('#drLimitKB').value = val;
  try{
    await api('/api/limit', {id: state.selectedId, bytes_per_sec: val * KB});
    SFX.tap(val ? 560 : 700);
    toast(val > 0 ? `Per-file cap: ${fmtSpeed(val * KB)}` : 'Per-file cap removed');
    await pollNow();
    await fetchInspectorDetail(state.selectedId);
  }catch(err){ toast(err.message); }
}
$$('[data-drcap]').forEach(b => b.addEventListener('click', () => applyInspectorLimitKB(b.dataset.drcap)));
$('#drApplyLimitBtn').addEventListener('click', () => applyInspectorLimitKB($('#drLimitKB').value));
$('#drLimitKB').addEventListener('keydown', e => { if(e.key === 'Enter'){ e.preventDefault(); applyInspectorLimitKB($('#drLimitKB').value); } });

/* ═════════════ Job, Table Sort, Multi-Select & Bulk Operations ═════════════ */
async function jobAction(act, id){
  try{
    if(act === 'pause') await api('/api/pause', {id});
    else if(act === 'resume') await api('/api/resume', {id});
    else if(act === 'prioritize_now'){ await api('/api/prioritize_now', {id}); toast('Downloading first (High priority)'); }
    else if(act === 'retry') await api('/api/refresh', {id});
    else if(act === 'cancel') await api('/api/cancel', {id});
    else if(act === 'delete'){
      const j = state.jobs.find(x => x.id === id);
      openConfirm({
        title: 'Remove Download',
        msg: `Remove "${j ? (j.filename || j.url) : id}" from OpenDL?`,
        checkLabel: 'Also delete downloaded / partial files from disk (purge)',
        checkDefault: false,
        okText: 'Remove',
        onOk: async (purge) => {
          try{
            await api('/api/rm', {id, purge});
            state.checkedIds.delete(id);
            if(state.selectedId === id) closeInspector();
            SFX.tap(440);
            toast(purge ? 'Removed & purged file' : 'Removed record');
            await pollNow();
          }catch(err){ toast(err.message); }
        }
      });
      return;
    }
    SFX.tap(act === 'pause' || act === 'cancel' ? 460 : 680);
    await pollNow();
    if(state.selectedId === id) await fetchInspectorDetail(id);
  }catch(e){ toast(e.message); }
}

/* Column Header Sorting */
$$('.dl-table th.sortable').forEach(th => th.addEventListener('click', () => {
  const k = th.dataset.sort;
  if(state.sortBy === k) state.sortDir = state.sortDir === 'asc' ? 'desc' : 'asc';
  else { state.sortBy = k; state.sortDir = (k === 'name' || k === 'status') ? 'asc' : 'desc'; }
  localStorage.setItem('opendl_sort_by', state.sortBy);
  localStorage.setItem('opendl_sort_dir', state.sortDir);
  SFX.tap(600);
  renderDownloads();
}));

/* Row Click, Checkbox (with Shift+Click range), Context Menu */
$('#chkAll').addEventListener('change', e => {
  if(e.target.checked) state.visibleIds.forEach(id => state.checkedIds.add(id));
  else state.visibleIds.forEach(id => state.checkedIds.delete(id));
  SFX.tap(580);
  renderDownloads();
});

$('#dlBody').addEventListener('click', e => {
  const row = e.target.closest('.dl-row');
  if(!row) return;
  const id = row.dataset.id;

  const chk = e.target.closest('.js-chk');
  if(chk || e.target.closest('.col-chk')){
    e.stopPropagation();
    const idx = state.visibleIds.indexOf(id);
    const want = chk ? chk.checked : !state.checkedIds.has(id);
    if(e.shiftKey && state.lastCheckedIdx !== null && idx !== -1){
      const lo = Math.min(state.lastCheckedIdx, idx), hi = Math.max(state.lastCheckedIdx, idx);
      for(let i = lo; i <= hi; i++){
        if(want) state.checkedIds.add(state.visibleIds[i]);
        else state.checkedIds.delete(state.visibleIds[i]);
      }
    } else {
      if(want) state.checkedIds.add(id);
      else state.checkedIds.delete(id);
    }
    state.lastCheckedIdx = idx;
    SFX.tap(want ? 640 : 500);
    renderDownloads();
    return;
  }

  const actBtn = e.target.closest('[data-act]');
  if(actBtn){
    e.stopPropagation();
    const act = actBtn.dataset.act;
    if(act === 'ctx'){
      const r = actBtn.getBoundingClientRect();
      openCtxMenu(id, r.right - 210, r.bottom + 6);
    } else {
      jobAction(act, id);
    }
    return;
  }
  SFX.glide();
  openInspector(id);
});

$('#dlBody').addEventListener('contextmenu', e => {
  const row = e.target.closest('.dl-row');
  if(!row) return;
  e.preventDefault();
  openCtxMenu(row.dataset.id, e.clientX, e.clientY);
});

/* Floating Bulk Action Bar */
$('#bulkClearBtn').addEventListener('click', () => { state.checkedIds.clear(); renderDownloads(); });
$$('[data-bulk]').forEach(b => b.addEventListener('click', async () => {
  const ids = [...state.checkedIds];
  if(!ids.length) return;
  const act = b.dataset.bulk;
  if(act === 'delete'){
    openConfirm({
      title: `Remove ${ids.length} Download(s)`,
      msg: `Remove ${ids.length} selected download(s) from OpenDL?`,
      checkLabel: 'Also delete downloaded / partial files from disk (purge)',
      checkDefault: false,
      okText: 'Remove Selected',
      onOk: async (purge) => {
        try{
          await Promise.all(ids.map(id => api('/api/rm', {id, purge})));
          if(state.selectedId && ids.includes(state.selectedId)) closeInspector();
          state.checkedIds.clear();
          SFX.tap(440);
          toast(`Removed ${ids.length} download(s)`);
          await pollNow();
        }catch(err){ toast(err.message); }
      }
    });
    return;
  }
  try{
    if(act === 'pause') await Promise.all(ids.map(id => api('/api/pause', {id})));
    else if(act === 'resume') await Promise.all(ids.map(id => api('/api/resume', {id})));
    else if(act === 'prio_high') await Promise.all(ids.map(id => api('/api/priority', {id, priority: 1})));
    else if(act === 'prio_normal') await Promise.all(ids.map(id => api('/api/priority', {id, priority: 0})));
    else if(act === 'prio_low') await Promise.all(ids.map(id => api('/api/priority', {id, priority: -1})));
    SFX.tap(640);
    toast(`Updated ${ids.length} download(s)`);
    await pollNow();
  }catch(err){ toast(err.message); }
}));

$('#bulkQueueSel').addEventListener('change', async e => {
  const q = e.target.value;
  if(!q) return;
  const ids = [...state.checkedIds];
  e.target.value = '';
  if(!ids.length) return;
  try{
    await Promise.all(ids.map(id => api('/api/job_edit', {id, queue: q})));
    SFX.tap(640);
    toast(`Moved ${ids.length} download(s) to "${q}"`);
    await pollNow();
  }catch(err){ toast(err.message); }
});

/* Inspector Footer Buttons */
$('#drToggleBtn').addEventListener('click', () => {
  const j = state.selectedDetail || state.jobs.find(x => x.id === state.selectedId);
  if(!j) return;
  jobAction((j.status === 'active' || j.status === 'queued') ? 'pause' : 'resume', j.id);
});
$('#drPrioNowBtn').addEventListener('click', () => state.selectedId && jobAction('prioritize_now', state.selectedId));
$('#drRetryBtn').addEventListener('click', () => state.selectedId && jobAction('retry', state.selectedId));
$('#drCancelBtn').addEventListener('click', () => state.selectedId && jobAction('cancel', state.selectedId));
$('#drDelBtn').addEventListener('click', () => state.selectedId && jobAction('delete', state.selectedId));

function copyText(text, lbl){
  if(navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).catch(()=>{});
  else { const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select(); try{document.execCommand('copy');}catch(e){} ta.remove(); }
  SFX.tap(720); toast(`${lbl} copied`);
}
$('#drOpenFolderBtn').addEventListener('click', async () => {
  const j = state.selectedDetail || state.jobs.find(x => x.id === state.selectedId);
  if(!j) return;
  try{
    const r = await api('/api/open_folder', {id: j.id});
    if(r && r.ok) toast('Opened folder');
    else toast((r && r.error) || 'Could not open folder');
  }catch(e){ toast(e.message || 'Could not open folder'); }
});
$('#drCopyBtn').addEventListener('click', () => {
  const j = state.selectedDetail || state.jobs.find(x => x.id === state.selectedId);
  if(j) copyText(j.url, 'URL');
});

$('#drVerifyBtn').addEventListener('click', async () => {
  if(!state.selectedId) return;
  const box = $('#drChecksumBox');
  box.style.display = 'block';
  box.textContent = 'Computing checksum…';
  try{
    const res = await api('/api/checksum', {id: state.selectedId});
    if(!res.ok){ box.innerHTML = `<span style="color:var(--cor-acc)">${esc(res.error || 'Verification failed')}</span>`; return; }
    const badge = res.matched === true ? '<b style="color:var(--eme-acc)">MATCHED ✓</b>'
                : res.matched === false ? '<b style="color:var(--cor-acc)">MISMATCH ✗</b>'
                : '<b style="color:var(--cya-acc)">COMPUTED</b>';
    box.innerHTML = `<div>${badge} <span class="mono">(${esc(res.checksum_type)})</span></div>
      <div class="mono" style="margin-top:4px;word-break:break-all;opacity:.85">${esc(res.checksum)}</div>`;
    SFX.chime();
  }catch(e){ box.textContent = e.message; }
});

/* Top Toolbar & Overflow Actions */
$('#filterInput').addEventListener('input', e => { state.searchQuery = e.target.value; state.lastCheckedIdx = null; renderDownloads(); });
$('#pauseAllBtn').addEventListener('click', async () => {
  try{
    const body = state.queueFilter ? {queue: state.queueFilter} : {};
    const r = await api('/api/pause_all', body);
    SFX.tap(460); toast(`Paused ${r.count || 0} transfer(s)`); await pollNow();
  }catch(e){ toast(e.message); }
});
$('#resumeAllBtn').addEventListener('click', async () => {
  try{
    const body = state.queueFilter ? {queue: state.queueFilter} : {};
    const r = await api('/api/resume_all', body);
    SFX.tap(680); toast(`Resumed ${r.count || 0} transfer(s)`); await pollNow();
  }catch(e){ toast(e.message); }
});
$('#retryFailedBtn').addEventListener('click', async () => {
  closeMoreMenu();
  const failed = state.jobs.filter(j => j.status === 'failed' && (!state.queueFilter || (j.queue || 'default') === state.queueFilter));
  if(!failed.length){ toast('No failed downloads to retry'); return; }
  try{
    await Promise.all(failed.map(j => api('/api/refresh', {id: j.id})));
    SFX.tap(660); toast(`Retrying ${failed.length} failed download(s)`); await pollNow();
  }catch(e){ toast(e.message); }
});
$('#cancelAllBtn').addEventListener('click', () => {
  closeMoreMenu();
  openConfirm({
    title: 'Cancel All Transfers',
    msg: 'Cancel all active, queued, and paused downloads? Partial files are preserved so you can retry later.',
    okText: 'Cancel All',
    onOk: async () => {
      try{ const r = await api('/api/cancel_all', {}); SFX.tap(420); toast(`Canceled ${r.count || 0} transfer(s)`); await pollNow(); }
      catch(e){ toast(e.message); }
    }
  });
});
$('#purgeDoneBtn').addEventListener('click', () => {
  closeMoreMenu();
  openConfirm({
    title: 'Clear Finished Records',
    msg: 'Remove all completed, failed, and canceled entries from the download list.',
    checkLabel: 'Also delete downloaded files from disk',
    checkDefault: false,
    okText: 'Clear Finished',
    onOk: async (remove_files) => {
      try{ const r = await api('/api/purge_completed', {remove_files}); SFX.tap(480); toast(`Cleared ${r.count || 0} record(s)`); await pollNow(); }
      catch(e){ toast(e.message); }
    }
  });
});

/* Bottom Status Bar: 1-Click Sequential Mode & Speed Cap */
async function toggleSequentialMode(){
  const cur = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  const target = cur > 1 ? 1 : Math.max(2, state.prevConc || 4);
  if(cur > 1){
    state.prevConc = cur;
    localStorage.setItem('opendl_prev_conc', String(cur));
  }
  try{
    const r = await api('/api/concurrency', {value: target});
    if(r.ok){
      state.stats.max_concurrent = r.max_concurrent;
      state.config.max_concurrent = r.max_concurrent;
      SFX.tap(target === 1 ? 520 : 680);
      renderSettings(); updateHeaderMeta(); renderStatusBarControls();
      toast(target === 1 ? 'Sequential 1-by-1 mode ON' : `Parallel mode ON (up to ${target})`);
    }
  }catch(e){ toast(e.message); }
}
$('#seqModeBtn').addEventListener('click', toggleSequentialMode);

/* ═════════════ Queues, Schedules, Events & Settings Handlers ═════════════ */
function openQueueModal(q=null){
  SFX.tap(600);
  $('#qModalTitle').textContent = q ? `Edit Queue: ${q.name}` : 'New Queue';
  $('#qName').value = q ? q.name : '';
  $('#qName').readOnly = !!q;
  $('#qConc').value = q ? q.concurrency : 4;
  $('#qPriority').value = q ? q.priority : 0;
  $('#qLimitKB').value = q && q.speed_limit ? Math.round(q.speed_limit / KB) : 0;
  $('#qDir').value = q && q.default_dir ? q.default_dir : '';
  const hooksOn = Boolean(state.config && state.config.allow_exec_hooks);
  $('#qOnSuccess').value = q && q.on_success ? q.on_success : '';
  $('#qOnStop').value = q && q.on_stop ? q.on_stop : '';
  $('#qOnSuccess').disabled = !hooksOn;
  $('#qOnStop').disabled = !hooksOn;
  $('#qOnSuccess').placeholder = hooksOn ? 'Optional shell command' : 'Disabled (--allow-exec-hooks required)';
  $('#qOnStop').placeholder = hooksOn ? 'Optional shell command' : 'Disabled (--allow-exec-hooks required)';
  $('#queueModal').classList.add('open');
}
$('#addQueueBtn').addEventListener('click', () => openQueueModal(null));
$('#qForm').addEventListener('submit', async e => {
  e.preventDefault();
  const name = $('#qName').value.trim();
  if(!name) return;
  const hooksOn = Boolean(state.config && state.config.allow_exec_hooks);
  const payload = {
    name,
    concurrency: Math.max(1, parseInt($('#qConc').value, 10) || 4),
    priority: parseInt($('#qPriority').value, 10) || 0,
    speed_limit: Math.max(0, (parseInt($('#qLimitKB').value, 10) || 0) * KB),
    default_dir: $('#qDir').value.trim() || null
  };
  if(hooksOn){
    payload.on_success = $('#qOnSuccess').value.trim() || null;
    payload.on_stop = $('#qOnStop').value.trim() || null;
  }
  try{
    const r = await api('/api/queue_add', payload);
    if(!r.ok){ toast(r.error || 'Failed to save queue'); return; }
    SFX.chime(); closeModal('queueModal'); toast(`Saved queue "${name}"`);
    await refreshQueues(); await pollNow();
  }catch(err){ toast(err.message); }
});

$('#queueGrid').addEventListener('click', async e => {
  const btn = e.target.closest('[data-qact]'); if(!btn) return;
  const act = btn.dataset.qact, qname = btn.dataset.qname;
  try{
    if(act === 'pause'){ const r = await api('/api/pause_all', {queue: qname}); SFX.tap(460); toast(`Paused ${r.count||0} in "${qname}"`); await pollNow(); }
    else if(act === 'resume'){ const r = await api('/api/resume_all', {queue: qname}); SFX.tap(680); toast(`Resumed ${r.count||0} in "${qname}"`); await pollNow(); }
    else if(act === 'edit'){ const q = state.queues.find(x => x.name === qname); if(q) openQueueModal(q); }
    else if(act === 'rm'){
      openConfirm({
        title: `Delete Queue "${qname}"`,
        msg: 'Jobs in this queue will be moved back to the default queue.',
        okText: 'Delete Queue',
        onOk: async () => {
          await api('/api/queue_rm', {name: qname});
          SFX.tap(440); toast(`Deleted queue "${qname}"`);
          await refreshQueues(); await pollNow();
        }
      });
    }
  }catch(err){ toast(err.message); }
});

/* Schedules */
function syncSchedKindFields(){
  const k = $('#sKind').value;
  $('#sAtField').style.display = k === 'interval' ? 'none' : 'flex';
  $('#sIntField').style.display = k === 'interval' ? 'flex' : 'none';
  $('#sDaysField').style.display = k === 'weekly' ? 'flex' : 'none';
}
$('#sKind').addEventListener('change', syncSchedKindFields);
$('#sDayPills').addEventListener('click', e => {
  const b = e.target.closest('.day-pill'); if(!b) return;
  b.classList.toggle('on'); SFX.tap(620);
});
$('#addSchedBtn').addEventListener('click', () => {
  SFX.tap(600); populateQueueSelects(); syncSchedKindFields();
  $('#schedModal').classList.add('open');
});
$('#sForm').addEventListener('submit', async e => {
  e.preventDefault();
  const kind = $('#sKind').value;
  const days = $$('#sDayPills .day-pill.on').map(b => parseInt(b.dataset.day, 10));
  try{
    await api('/api/schedule', {
      kind,
      at: $('#sAt').value.trim() || null,
      interval_seconds: kind === 'interval' ? (parseInt($('#sInt').value, 10) || 60) : 0,
      days: kind === 'weekly' ? days : [],
      target: $('#sTarget').value.trim() || 'default',
      queue: $('#sQueue').value || 'default',
      start: $('#sStart').value.trim() || null,
      stop: $('#sStop').value.trim() || null,
      tz: $('#sTz').value.trim() || 'local',
      url: $('#sUrl').value.trim() || null
    });
    SFX.chime(); closeModal('schedModal'); $('#sUrl').value = '';
    toast('Schedule created');
    await refreshSchedules();
  }catch(err){ toast(err.message); }
});
$('#schedGrid').addEventListener('click', async e => {
  const sw = e.target.closest('[data-stoggle]');
  if(sw){
    try{
      const r = await api('/api/schedule_toggle', {id: sw.dataset.stoggle});
      SFX.tap(r.enabled ? 680 : 460);
      await refreshSchedules();
    }catch(err){ toast(err.message); }
    return;
  }
  const rm = e.target.closest('[data-srm]');
  if(rm){
    try{
      await api('/api/schedule_rm', {id: rm.dataset.srm});
      SFX.tap(440); toast('Schedule removed');
      await refreshSchedules();
    }catch(err){ toast(err.message); }
  }
});

/* Events */
$('#evFilterGroup').addEventListener('click', e => {
  const b = e.target.closest('[data-evf]'); if(!b) return;
  state.evFilter = b.dataset.evf;
  $$('#evFilterGroup .seg-fbtn').forEach(x => x.classList.toggle('active', x === b));
  SFX.tap(600); renderEvents();
});
$('#refreshEvBtn').addEventListener('click', () => { SFX.tap(600); refreshEvents(); });
$('#exportEvBtn').addEventListener('click', () => copyText(JSON.stringify(state.events, null, 2), 'Events JSON'));

/* Settings & Appearance */
$('#themeGrid').addEventListener('click', e => {
  const sw = e.target.closest('[data-tidx]'); if(!sw) return;
  SFX.chime(); applyTheme(parseInt(sw.dataset.tidx, 10));
});
function cycleTheme(){
  const prev = state.themeIdx, next = (state.themeIdx + 1) % THEMES.length;
  SFX.chime(); applyTheme(next);
  toast(`Theme · ${THEMES[next].name}`, 'Undo', () => { SFX.chime(); applyTheme(prev); });
}
$('#quickThemeBtn').addEventListener('click', cycleTheme);

function applySpotlight(on){
  state.spotlight = !!on;
  localStorage.setItem('opendl_spotlight', state.spotlight ? '1' : '0');
  document.body.classList.toggle('spotlight-on', state.spotlight);
  $('#swSpotlight').classList.toggle('on', state.spotlight);
}
$('#swSpotlight').addEventListener('click', () => { applySpotlight(!state.spotlight); SFX.tap(620); });
$('#swAudio').addEventListener('click', e => {
  const next = !SFX.isEnabled(); SFX.setEnabled(next);
  e.currentTarget.classList.toggle('on', next);
  if(next) SFX.tap(680);
});

async function updateConfig(patch, msg='Settings saved'){
  try{
    const res = await api('/api/config', patch);
    if(res.ok && res.data){
      state.config = res.data;
      if(res.data.max_concurrent !== undefined) state.stats.max_concurrent = res.data.max_concurrent;
      renderSettings(); renderSpark(); updateHeaderMeta();
      if(msg) toast(msg);
    }
  }catch(e){ toast(e.message); }
}

$('#concDec').addEventListener('click', async () => {
  const cur = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  if(cur <= 1) return;
  try{
    const r = await api('/api/concurrency', {value: cur - 1});
    if(r.ok){ state.stats.max_concurrent = r.max_concurrent; state.config.max_concurrent = r.max_concurrent; SFX.tap(480); renderSettings(); updateHeaderMeta(); }
  }catch(e){ toast(e.message); }
});
$('#concInc').addEventListener('click', async () => {
  const cur = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  if(cur >= 32) return;
  try{
    const r = await api('/api/concurrency', {value: cur + 1});
    if(r.ok){ state.stats.max_concurrent = r.max_concurrent; state.config.max_concurrent = r.max_concurrent; SFX.tap(660); renderSettings(); updateHeaderMeta(); }
  }catch(e){ toast(e.message); }
});
$('#defConnDec').addEventListener('click', () => {
  const cur = state.config.default_connections || 4;
  if(cur > 1){ SFX.tap(480); updateConfig({default_connections: cur - 1}, null); }
});
$('#defConnInc').addEventListener('click', () => {
  const cur = state.config.default_connections || 4;
  if(cur < 32){ SFX.tap(660); updateConfig({default_connections: cur + 1}, null); }
});
$('#defBackendSel').addEventListener('change', e => { SFX.tap(600); updateConfig({backend: e.target.value}, `Default backend: ${e.target.value}`); });
$('#globalCapSel').addEventListener('change', e => {
  const v = parseInt(e.target.value, 10) || 0;
  SFX.tap(v ? 500 : 700);
  updateConfig({speed_limit: v}, v ? `Global cap: ${fmtSpeed(v)}` : 'Global cap lifted');
});
$('#saveDirBtn').addEventListener('click', () => {
  const d = $('#defDirInput').value.trim();
  if(d){ SFX.tap(640); updateConfig({download_dir: d}, 'Save directory updated'); }
});
$('#swAutoCat').addEventListener('click', () => { SFX.tap(600); updateConfig({auto_categorize: !state.config.auto_categorize}, null); });
if($('#dupPolicySel')) $('#dupPolicySel').addEventListener('change', e => {
  SFX.tap(600); updateConfig({duplicate_policy: e.target.value}, `Duplicate policy: ${e.target.value}`);
});
if($('#proxyModeSel')) $('#proxyModeSel').addEventListener('change', e => {
  const pm = e.target.value;
  if($('#proxyUrlRow')) $('#proxyUrlRow').style.display = pm === 'custom' ? 'flex' : 'none';
  SFX.tap(600);
  const patch = {proxy_mode: pm};
  if(pm === 'custom' && $('#proxyUrlInput')) patch.proxy_url = $('#proxyUrlInput').value.trim();
  updateConfig(patch, `Proxy mode: ${pm}`);
});
if($('#saveProxyBtn')) $('#saveProxyBtn').addEventListener('click', () => {
  const pu = $('#proxyUrlInput') ? $('#proxyUrlInput').value.trim() : '';
  SFX.tap(640);
  const safeLbl = pu.replace(/\/\/([^:@/\s]+):([^@/\s]+)@/, '//$1:***@');
  updateConfig({proxy_mode: 'custom', proxy_url: pu}, pu ? `Proxy set to ${safeLbl}` : 'Custom proxy cleared');
});

/* Domain Rules */
$('#domainRuleForm').addEventListener('submit', async e => {
  e.preventDefault();
  const dom = $('#domHost').value.trim().toLowerCase();
  if(!dom) return;
  const rateKB = parseInt($('#domRate').value, 10);
  const user = $('#domUser').value.trim();
  const pass = $('#domPass').value;
  const cookie = $('#domCookie').value.trim();
  const insecure = $('#domInsecure').checked;
  try{
    if(!isNaN(rateKB)) await api('/api/domain_limit', {domain: dom, rate: Math.max(0, rateKB * KB)});
    if(user || pass || cookie || insecure){
      await api('/api/domain_auth', {
        domain: dom,
        username: user || undefined,
        password: pass || undefined,
        cookie: cookie || undefined,
        insecure_tls: insecure
      });
    }
    SFX.chime();
    $('#domHost').value = ''; $('#domRate').value = ''; $('#domUser').value = ''; $('#domPass').value = ''; $('#domCookie').value = ''; $('#domInsecure').checked = false;
    toast(`Updated rules for ${dom}`);
    await refreshConfig();
  }catch(err){ toast(err.message); }
});
$('#domainRulesList').addEventListener('click', async e => {
  const btn = e.target.closest('[data-domrm]'); if(!btn) return;
  const dom = btn.dataset.domrm;
  try{
    await Promise.all([
      api('/api/domain_limit', {domain: dom, rate: 0}),
      api('/api/domain_auth', {domain: dom, remove: true})
    ]);
    SFX.tap(440); toast(`Cleared rules for ${dom}`);
    await refreshConfig();
  }catch(err){ toast(err.message); }
});

/* Session Auth, Auth Modal, Rotate & Daemon Stop */
function openAuthModal(){
  if(!$('#authModal')) return;
  $('#authTokenInput').value = '';
  $('#authModal').classList.add('open');
  setTimeout(()=>$('#authTokenInput').focus(), 100);
}
async function saveAndConnectToken(raw){
  const tok = (raw || '').trim();
  if(!tok){ toast('Enter daemon token'); return false; }
  try{
    const r = await api('/api/auth/login', {token: tok});
    if(!r || !r.ok){
      setConnState('auth', (r && r.error) || 'Invalid daemon token');
      toast((r && r.error) || 'Invalid daemon token');
      return false;
    }
    manualSignedOut = false;
    autoLocalAuthAttempted = false;
    lastRotatedToken = '';
    if($('#tokenInput')) $('#tokenInput').value = '';
    if($('#authTokenInput')) $('#authTokenInput').value = '';
    await pollAll();
    return true;
  }catch(e){
    setConnState('auth', e.message || 'Authentication failed');
    toast(e.message || 'Authentication failed');
    return false;
  }
}
$('#openAuthBtn').addEventListener('click', openAuthModal);
$('#retryConnBtn').addEventListener('click', () => { SFX.tap(600); pollAll(); });
$('#tokenForm').addEventListener('submit', async e => {
  e.preventDefault();
  const ok = await saveAndConnectToken($('#authTokenInput').value);
  if(ok){ SFX.chime(); closeModal('authModal'); toast('Signed in with HttpOnly session cookie'); }
});
$('#applyTokenBtn').addEventListener('click', async () => {
  const ok = await saveAndConnectToken($('#tokenInput').value);
  if(ok){ SFX.chime(); toast('Signed in with HttpOnly session cookie'); }
});
if($('#logoutBtn')) $('#logoutBtn').addEventListener('click', async () => {
  try{
    await api('/api/auth/logout', {});
    manualSignedOut = true;
    lastRotatedToken = '';
    if($('#tokenInput')) $('#tokenInput').value = '';
    setConnState('auth', 'Signed out — enter daemon token to reconnect');
    SFX.tap(460); toast('Signed out');
  }catch(e){ toast(e.message); }
});
$('#toggleTokVisBtn').addEventListener('click', async () => {
  const inp = $('#tokenInput');
  const show = inp.type === 'password';
  if(show && !inp.value && state.connected){
    try{
      const r = await api('/api/token_reveal', {});
      if(r && r.ok && r.token) inp.value = r.token;
    }catch(_){}
  }
  inp.type = show ? 'text' : 'password';
  $('#toggleTokVisBtn').textContent = show ? 'Hide' : 'Show';
});
$('#copyTokenBtn').addEventListener('click', async () => {
  let val = ($('#tokenInput').value || lastRotatedToken || '').trim();
  if(!val && state.connected){
    try{
      const r = await api('/api/token_reveal', {});
      if(r && r.ok && r.token) val = String(r.token).trim();
    }catch(_){}
  }
  if(!val){ toast('Sign in on localhost or run `opendl token` to copy the bearer token'); return; }
  copyText(val, 'Bearer token');
});

/* One-Click Browser Extension Pairing (loopback-only postMessage bridge) */
let extDetected = false;
let extPairPendingTimer = null;
let extBannerDismissed = false;
let extAutoConnectRequested = false;
try{
  const qsParams = new URLSearchParams(location.search || '');
  if(qsParams.get('connect_ext') === '1'){
    extAutoConnectRequested = true;
    qsParams.delete('connect_ext');
    const cleanSearch = qsParams.toString();
    history.replaceState(null, '', location.pathname + (cleanSearch ? '?' + cleanSearch : '') + (location.hash || ''));
  }
}catch(_){}

function setExtHint(text){
  const el = $('#extPairHint');
  if(el) el.textContent = text || '';
}
function hideExtBanner(){
  const b = $('#extPairBanner');
  if(b) b.classList.remove('show');
}
function showExtBanner(msg){
  if(extBannerDismissed) return;
  const b = $('#extPairBanner');
  if(!b) return;
  const txt = $('#extPairBannerText');
  if(txt && msg) txt.textContent = msg;
  b.classList.add('show');
}
function pingBrowserExtension(){
  try{
    window.postMessage({type:'OPENDL_EXT_PING', daemonUrl: location.origin}, location.origin);
  }catch(_){}
}
async function pairBrowserExtension(opts){
  const silent = Boolean(opts && opts.silent);
  if(!state.connected){
    if(!silent) toast('Sign in to the dashboard first');
    return;
  }
  try{
    const r = await api('/api/token_reveal', {});
    if(!r || !r.ok || !r.token){
      if(!silent) toast((r && r.error) || 'Could not reveal daemon token (loopback only)');
      return;
    }
    const token = String(r.token).trim();
    const daemonUrl = location.origin;
    clearTimeout(extPairPendingTimer);
    extPairPendingTimer = setTimeout(() => {
      extPairPendingTimer = null;
      if(!silent){
        copyText(token, 'Bearer token');
        toast('Extension not detected on this tab — token copied! Load/reload the extension or paste in Options.');
        setExtHint(`Daemon URL: ${daemonUrl} · Token copied to clipboard.`);
      }
    }, 1200);
    window.postMessage({type:'OPENDL_PAIR_EXTENSION', daemonUrl, token}, location.origin);
  }catch(e){
    if(!silent) toast(e.message || 'Extension pairing failed');
  }
}
window.addEventListener('message', ev => {
  if(ev.source !== window || ev.origin !== location.origin) return;
  const d = ev.data;
  if(!d || typeof d !== 'object') return;
  if(d.type === 'OPENDL_EXT_STATUS'){
    extDetected = true;
    const urlMatches = String(d.daemonUrl || '').replace(/\/+$/, '') === location.origin;
    if(d.paired && urlMatches){
      hideExtBanner();
      setExtHint(`Browser extension connected to ${location.origin}`);
    } else if(extAutoConnectRequested && state.connected){
      extAutoConnectRequested = false;
      pairBrowserExtension({silent:false});
    } else {
      const msg = d.paired && !urlMatches
        ? `OpenDL extension points to ${d.daemonUrl || 'another port'} — click Connect to sync with ${location.origin}`
        : `OpenDL browser extension detected — click Connect Extension to pair ${location.origin} automatically`;
      showExtBanner(msg);
      setExtHint('Extension detected · click Connect Extension to sync URL & token.');
    }
  } else if(d.type === 'OPENDL_PAIR_EXTENSION_OK'){
    clearTimeout(extPairPendingTimer);
    extPairPendingTimer = null;
    extDetected = true;
    hideExtBanner();
    setExtHint(`Browser extension connected to ${location.origin}`);
    SFX.chime();
    toast('Browser extension connected & synced!');
  } else if(d.type === 'OPENDL_PAIR_EXTENSION_ERR'){
    clearTimeout(extPairPendingTimer);
    extPairPendingTimer = null;
    toast(d.error || 'Extension pairing failed');
  }
});
if($('#pairExtBtn')) $('#pairExtBtn').addEventListener('click', () => { SFX.tap(640); pairBrowserExtension(); });
if($('#bannerPairExtBtn')) $('#bannerPairExtBtn').addEventListener('click', () => { SFX.tap(640); pairBrowserExtension(); });
if($('#dismissExtBannerBtn')) $('#dismissExtBannerBtn').addEventListener('click', () => { extBannerDismissed = true; hideExtBanner(); });
let tokenRotating = false;
$('#rotateTokenBtn').addEventListener('click', async () => {
  if(tokenRotating) return;
  tokenRotating = true;
  try {
    const r = await api('/api/token_rotate', {});
    if (r && r.token) {
      lastRotatedToken = r.token;
      $('#tokenInput').value = r.token;
      if (typeof renderMcpSnippet === 'function') renderMcpSnippet();
      SFX.chime();
      if (extDetected) {
        window.postMessage({type:'OPENDL_PAIR_EXTENSION', daemonUrl: location.origin, token: r.token}, location.origin);
        toast('Bearer token rotated & synced to browser extension');
      } else {
        toast('Bearer token rotated (displayed once; copy now if needed)');
      }
    }
  } catch (e) { toast(e.message || 'Rotate failed'); }
  finally {
    tokenRotating = false;
    if(state.polling) pollNow();
  }
});
$('#mcpModeGroup').addEventListener('click', e => {
  const b = e.target.closest('[data-mcpmode]'); if(!b) return;
  state.mcpMode = b.dataset.mcpmode;
  $$('#mcpModeGroup .seg-fbtn').forEach(x => x.classList.toggle('active', x === b));
  SFX.tap(600); renderMcpSnippet();
});
$('#copyMcpBtn').addEventListener('click', () => copyText($('#mcpSnippet').textContent, 'MCP JSON'));
$('#swConn').addEventListener('click', e => {
  state.polling = !state.polling;
  e.currentTarget.classList.toggle('on', state.polling);
  SFX.tap(state.polling ? 680 : 420);
  if(state.polling) pollNow();
  else setConnState('offline', 'Polling paused');
});
$('#stopDaemonBtn').addEventListener('click', () => {
  openConfirm({
    title: 'Stop OpenDL Daemon',
    msg: 'Shut down the running OpenDL web daemon gracefully? Active jobs will pause/requeue for resume.',
    okText: 'Stop Daemon',
    onOk: async () => {
      try{ await api('/api/stop', {}); state.polling = false; setConnState('offline', 'Daemon stopped'); toast('Daemon stopping…'); }
      catch(err){ toast(err.message); }
    }
  });
});

function updateFullscreenUI(){
  const fs = !!(document.fullscreenElement || document.webkitFullscreenElement);
  const ico = $('#fsIco');
  if(ico) ico.setAttribute('href', fs ? '#i-fullscreen-exit' : '#i-fullscreen');
  const btn = $('#fullscreenBtn');
  if(btn) btn.setAttribute('title', fs ? 'Exit Fullscreen (F)' : 'Toggle Fullscreen (F)');
}
function toggleFullscreen(){
  SFX.tap(620);
  const docEl = document.documentElement;
  if(!(document.fullscreenElement || document.webkitFullscreenElement)){
    const fn = docEl.requestFullscreen || docEl.webkitRequestFullscreen;
    if(fn) Promise.resolve(fn.call(docEl)).catch(()=>{});
  } else {
    const fn = document.exitFullscreen || document.webkitExitFullscreen;
    if(fn) Promise.resolve(fn.call(document)).catch(()=>{});
  }
}
if($('#fullscreenBtn')) $('#fullscreenBtn').addEventListener('click', toggleFullscreen);
document.addEventListener('fullscreenchange', updateFullscreenUI);
document.addEventListener('webkitfullscreenchange', updateFullscreenUI);

/* Keyboard Shortcuts */
addEventListener('keydown', e => {
  if(e.key === 'Escape'){
    ['addModal','queueModal','schedModal','authModal','confirmModal','refreshUrlModal'].forEach(closeModal);
    closeMoreMenu();
    closeCtxMenu();
    if(state.selectedId) closeInspector();
    else if(state.checkedIds.size){ state.checkedIds.clear(); renderDownloads(); }
    setMobileMenu(false);
    return;
  }
  const tag = document.activeElement ? document.activeElement.tagName : '';
  if(tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a' && state.activeView === 'downloads'){
    e.preventDefault();
    state.visibleIds.forEach(id => state.checkedIds.add(id));
    renderDownloads();
    return;
  }
  if(e.ctrlKey || e.metaKey || e.altKey) return;
  if(e.key === 'n' || e.key === 'N'){ e.preventDefault(); openAddModal(); }
  else if(e.key === 'q' || e.key === 'Q'){ toggleSequentialMode(); }
  else if(e.key === 'g' || e.key === 'G'){ cycleTheme(); }
  else if(e.key === 's' || e.key === 'S'){ SFX.tap(580); navigate('settings'); }
  else if(e.key === 'f' || e.key === 'F'){ e.preventDefault(); toggleFullscreen(); }
  else if(e.key === '[' || e.key === 'b' || e.key === 'B'){ toggleSidebarCollapse(); }
  else if(e.key === '/'){ e.preventDefault(); navigate('downloads', state.statusFilter); $('#filterInput').focus(); }
});

/* ═════════════ Live Polling & 60fps Wave Interpolation ═════════════ */
async function refreshQueues(){
  try{
    const r = await api('/api/queues');
    if(r.ok){ state.queues = r.data || []; populateQueueSelects(); if(state.activeView==='queues') renderQueues(); renderCounts(); }
  }catch(_){}
}
async function refreshSchedules(){
  try{
    const r = await api('/api/schedules');
    if(r.ok){ state.schedules = r.data || []; if(state.activeView==='schedules') renderSchedules(); renderCounts(); }
  }catch(_){}
}
async function refreshEvents(){
  try{
    const r = await api('/api/events?limit=100');
    if(r.ok){
      state.events = r.data || [];
      if(state.activeView==='events') renderEvents();
      if(state.selectedId && state.drTab === 'events') renderInspectorEvents();
      renderCounts();
    }
  }catch(_){}
}
async function refreshConfig(){
  try{
    const r = await api('/api/config');
    if(r.ok && r.data){ state.config = r.data; renderSettings(); renderSpark(); }
  }catch(_){}
}

let pollingInFlight = false, lastPollSig = '';
function _snapSig(stats, jobs){
  const s = `${stats.total||0}:${stats.active||0}:${stats.queued||0}:${stats.paused||0}:${stats.completed||0}:${stats.failed||0}:${stats.canceled||0}:${stats.missing||0}:${stats.downloading_bytes_per_sec||0}:${stats.max_concurrent||0}`;
  const j = jobs.map(x => `${x.id}:${x.status}:${x.downloaded}:${x.total}:${x.speed}:${x.error||''}:${x.filename||''}:${x.connections}:${x.queue||''}:${x.priority||0}:${x.backend||''}:${x.category||''}:${x.speed_limit||0}:${x.file_missing?1:0}`).join('|');
  return s + '||' + j;
}
async function pollNow(){
  if(!state.polling || pollingInFlight || tokenRotating) return;
  pollingInFlight = true;
  try{
    const qs = state.selectedId ? ('?job_id=' + encodeURIComponent(state.selectedId)) : '';
    const snap = await api('/api/snapshot' + qs);
    const data = (snap && snap.ok && snap.data) ? snap.data : null;
    if(!data) return;
    setConnState('ok', 'Daemon live');
    autoLocalAuthAttempted = false;
    state.stats = data.stats || state.stats;
    state.jobs = (data.jobs || []).slice();
    if(data.config) Object.assign(state.config, data.config);
    renderSnailBtn();

    const nowPerf = performance.now();
    const dtSec = Math.min(5, Math.max(0.05, (nowPerf - state.lastPollAt) / 1000));
    state.lastPollAt = nowPerf;
    const spd = Number(state.stats.downloading_bytes_per_sec) || 0;
    state.sessionBytes += spd * dtSec;
    if(spd > state.peakSpeed) state.peakSpeed = spd;
    const prevSpd = state.throughput[state.throughput.length - 1] || 0;
    state.throughput.push(spd);
    if(state.throughput.length > 40) state.throughput.shift();

    const sig = _snapSig(state.stats, state.jobs);
    const changed = sig !== lastPollSig;
    lastPollSig = sig;

    if(changed){
      renderCounts();
      if(state.activeView === 'downloads') renderDownloads();
      else if(state.activeView === 'queues') renderQueues();
    }
    if(changed || spd > 0 || prevSpd > 0) renderSpark();
    ensureWaveLoop();

    if(data.selected && state.selectedId === data.selected.id){
      state.selectedDetail = data.selected;
      renderInspectorData(data.selected);
    } else if(state.selectedId && !data.selected && !state.jobs.some(x => x.id === state.selectedId)){
      closeInspector();
    }
  }catch(e){
    const needAuth = e.code === 401;
    if(needAuth && !manualSignedOut && !autoLocalAuthAttempted && isLocalLoopbackPage()){
      autoLocalAuthAttempted = true;
      try{
        await fetch('/', {credentials:'same-origin', cache:'no-store'});
        pollingInFlight = false;
        return await pollNow();
      }catch(_){}
    }
    setConnState(needAuth ? 'auth' : 'offline', e.message);
    if(needAuth && !state.authModalShown){
      state.authModalShown = true;
      openAuthModal();
    }
    updateHeaderMeta();
  }finally{
    pollingInFlight = false;
  }
}

async function pollAll(){
  await pollNow();
  if(state.connected){
    pingBrowserExtension();
    if(extAutoConnectRequested && extDetected){
      extAutoConnectRequested = false;
      pairBrowserExtension({silent:false});
    }
    await Promise.all([refreshConfig(), refreshQueues(), refreshSchedules(), refreshEvents()]);
  }
}

let pollTimer = null;
function schedulePoll(){
  clearTimeout(pollTimer);
  const hasActive = (state.stats.active || 0) > 0;
  const dockLive = Boolean(state.selectedId && !state.dockMinimized && hasActive);
  const delay = document.hidden ? 3000 : (dockLive ? 550 : (hasActive ? 700 : 1500));
  pollTimer = setTimeout(async () => {
    if(!document.hidden && state.polling){
      await pollNow();
      if(state.connected){
        if(state.activeView === 'events') await refreshEvents();
        else if(state.activeView === 'schedules') await refreshSchedules();
      }
    }
    schedulePoll();
  }, delay);
}
document.addEventListener('visibilitychange', () => {
  ensureWaveLoop();
  if(!document.hidden && state.polling) pollNow();
});

let waveRafId = null;
function _shouldRunWave(){
  return !reduce && state.activeView === 'downloads' && !document.hidden && state.jobs.some(j => j.status === 'active');
}
function ensureWaveLoop(){
  if(_shouldRunWave()){
    if(waveRafId === null) waveRafId = requestAnimationFrame(animWave);
  } else if(waveRafId !== null){
    cancelAnimationFrame(waveRafId);
    waveRafId = null;
  }
}
function animWave(){
  if(!_shouldRunWave()){ waveRafId = null; return; }
  wavePhase -= 0.14;
  for(const j of state.jobs){
    if(j.status === 'active'){
      const isStream = !(Number(j.total) > 0);
      const target = isStream ? 100 : Math.min(100, Math.max(0, Number(j.progress) || 0));
      const cur = state.visualPct.get(j.id) ?? target;
      const next = isStream ? 100 : (cur + (target - cur) * 0.18);
      state.visualPct.set(j.id, next);
      const path = document.querySelector(`.dl-wave[data-wid="${CSS.escape(j.id)}"]`);
      if(path) path.setAttribute('d', wavePath(next, true));
    }
  }
  waveRafId = requestAnimationFrame(animWave);
}

function renderSnailBtn(){
  const btn = $('#snailModeBtn');
  if(!btn) return;
  const on = Boolean(state.config && state.config.snail_mode);
  btn.classList.toggle('c-amber', on);
  btn.classList.toggle('c-surface', !on);
  btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  const lbl = $('#snailModeLbl');
  if(lbl) lbl.textContent = on ? 'Snail ON' : 'Snail';
}
const _snailBtn = $('#snailModeBtn');
if(_snailBtn){
  _snailBtn.addEventListener('click', async () => {
    try{
      const r = await api('/api/snail', {});
      if(r && r.ok && r.data){
        Object.assign(state.config, r.data);
        renderSnailBtn();
        toast(r.data.snail_mode ? 'Snail Mode enabled' : `Restored traffic mode: ${r.data.traffic_mode || 'high'}`, 'info');
        pollNow();
      }
    }catch(e){
      toast(e.message || 'Failed to toggle Snail Mode', 'err');
    }
  });
}

/* Boot */
if(window.OpenDLDock) window.OpenDLDock.init();
else {
  setTimeout(() => toast('OpenDL was updated — restart "opendl web" to load the new Bottom Dock UI', 'OK'), 400);
}
applyTheme(state.themeIdx);
applySpotlight(state.spotlight);
$('#swAudio').classList.toggle('on', SFX.isEnabled());
renderSnailBtn();
renderSpark();
capturePairCodeFromFragment();
(async () => {
  await tryPairBootstrap();
  await pollAll();
})().finally(schedulePoll);
