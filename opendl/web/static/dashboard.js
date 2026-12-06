/* ═════════════ 6 Curated Sea Glass Themes (5 Dark + 1 Light) ═════════════ */
const THEMES = [
  {
    name:'Abyssal', light:false, bg:'#070a12', glow:'rgba(105,118,255,.13)', glow2:'rgba(34,211,238,.08)',
    surf:['#161e34','#0c1121','#eaf0ff','#8a9bff'],
    ind: ['#333b7a','#1f2454','#f2f4ff','#8d9bff'],
    cya: ['#12384b','#0b2333','#e2fbff','#38e8df'],
    amb: ['#3d2f16','#261c0d','#fff4d6','#fbbf24'],
    vio: ['#372054','#211236','#f5e8ff','#c084fc'],
    eme: ['#12382c','#0a241c','#e0fff2','#34d399'],
    cor: ['#451c27','#2b1018','#ffe6ea','#fb7185']
  },
  {
    name:'Obsidian Reef', light:false, bg:'#060f11', glow:'rgba(45,212,191,.13)', glow2:'rgba(56,189,248,.08)',
    surf:['#12252c','#09151a','#e6fbfc','#38e8df'],
    ind: ['#1a4659','#0f2d3b','#e8f9ff','#38bdf8'],
    cya: ['#114242','#0a292a','#e0fffd','#2dd4bf'],
    amb: ['#3d3118','#261d0e','#fff5d6','#facc15'],
    vio: ['#2d244d','#1b1533','#efe8ff','#a78bfa'],
    eme: ['#134232','#0b2b20','#e2ffef','#4ade80'],
    cor: ['#472126','#2c1317','#ffe8eb','#fb7185']
  },
  {
    name:'Amethyst', light:false, bg:'#0b0714', glow:'rgba(192,132,252,.14)', glow2:'rgba(244,114,182,.08)',
    surf:['#201738','#130d22','#f2ebff','#c084fc'],
    ind: ['#4c2b82','#301957','#f8f0ff','#d8b4fe'],
    cya: ['#1a3552','#102136','#e6f7ff','#60a5fa'],
    amb: ['#422f1a','#291c0f','#fff3db','#fbbf24'],
    vio: ['#4b2063','#2e123f','#fce8ff','#e879f9'],
    eme: ['#163b33','#0c241f','#e2fff6','#34d399'],
    cor: ['#4f1e32','#32111f','#ffe6f0','#f472b6']
  },
  {
    name:'Volcanic', light:false, bg:'#100a08', glow:'rgba(251,146,60,.13)', glow2:'rgba(244,63,94,.08)',
    surf:['#271c18','#17100d','#fff0e8','#fb923c'],
    ind: ['#542f1c','#361c0f','#fff3eb','#fb923c'],
    cya: ['#1b3842','#10232a','#e6faff','#38bdf8'],
    amb: ['#4a3514','#2e200b','#fff6d6','#facc15'],
    vio: ['#3d2345','#26142c','#f7e8ff','#c084fc'],
    eme: ['#1a3827','#0f2418','#e4ffef','#4ade80'],
    cor: ['#541e22','#361114','#ffe6e8','#fb7185']
  },
  {
    name:'Lunar Slate', light:false, bg:'#090c11', glow:'rgba(148,163,184,.12)', glow2:'rgba(96,165,250,.07)',
    surf:['#1b222e','#10151d','#eef3fa','#94a3b8'],
    ind: ['#2c3c5c','#1a253b','#eef5ff','#60a5fa'],
    cya: ['#183642','#0e222b','#e6fbff','#22d3ee'],
    amb: ['#3d331d','#261f11','#fff6db','#fbbf24'],
    vio: ['#322647','#1f172e','#f3ebff','#a78bfa'],
    eme: ['#16382d','#0d241c','#e2fff4','#34d399'],
    cor: ['#452126','#2b1317','#ffe8eb','#fb7185']
  },
  {
    name:'Sea Glass Light', light:true, bg:'#f1f2ef', glow:'rgba(154,166,244,.22)', glow2:'rgba(146,227,214,.2)',
    surf:['#fafaf8','#e8eae7','#232940','#4e5ce6'],
    ind: ['#c8cafe','#98a5f5','#1f2775','#4e5ce6'],
    cya: ['#c9f5ef','#96e3d8','#0c5452','#0e9f99'],
    amb: ['#feeeb9','#f6c774','#5e340a','#c97a12'],
    vio: ['#f0bef5','#da90ee','#541970','#9d3bc7'],
    eme: ['#d2f7cc','#9ee59b','#185424','#1d8f44'],
    cor: ['#fabab0','#ef8a7f','#761d19','#d9423a']
  }
];

/* ═════════════ Tactile Glass Foley Audio (Web Audio API, harmonic sine + triangle) ═════════════ */
const SFX = (()=>{
  let ctx = null;
  let enabled = localStorage.getItem('opendl_sfx') !== '0';
  function ensure(){
    if(!enabled) return null;
    if(!ctx){ const AC = window.AudioContext || window.webkitAudioContext; if(!AC) return null; ctx = new AC(); }
    if(ctx.state === 'suspended') ctx.resume().catch(()=>{});
    return ctx;
  }
  function tap(freq=640, dur=0.072, vol=0.042){
    const c = ensure(); if(!c) return;
    const t = c.currentTime, o = c.createOscillator(), o2 = c.createOscillator(), g = c.createGain(), g2 = c.createGain();
    o.type = 'sine'; o2.type = 'triangle';
    o.frequency.setValueAtTime(freq, t);
    o.frequency.exponentialRampToValueAtTime(freq * 0.78, t + dur);
    o2.frequency.setValueAtTime(freq * 2.42, t);
    o2.frequency.exponentialRampToValueAtTime(freq * 1.9, t + dur * 0.65);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.linearRampToValueAtTime(vol, t + 0.005);
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    g2.gain.value = 0.22;
    o.connect(g); o2.connect(g2); g2.connect(g); g.connect(c.destination);
    o.start(t); o2.start(t); o.stop(t + dur + 0.01); o2.stop(t + dur + 0.01);
  }
  function glide(){
    const c = ensure(); if(!c) return;
    const t = c.currentTime, o = c.createOscillator(), g = c.createGain();
    o.type = 'sine'; o.frequency.setValueAtTime(340, t);
    o.frequency.exponentialRampToValueAtTime(520, t + 0.09);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.linearRampToValueAtTime(0.036, t + 0.015);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.11);
    o.connect(g); g.connect(c.destination);
    o.start(t); o.stop(t + 0.12);
  }
  function chime(){
    const c = ensure(); if(!c) return;
    [523.25, 659.25, 783.99, 1046.5].forEach((f, i)=>{
      const t = c.currentTime + i * 0.05, o = c.createOscillator(), g = c.createGain();
      o.type = 'sine'; o.frequency.setValueAtTime(f, t);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.linearRampToValueAtTime(0.032, t + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.32);
      o.connect(g); g.connect(c.destination);
      o.start(t); o.stop(t + 0.34);
    });
  }
  return {tap, glide, chime, setEnabled:v=>{enabled=!!v; localStorage.setItem('opendl_sfx', enabled?'1':'0');}, isEnabled:()=>enabled};
})();

/* ═════════════ Token & Core Utilities ═════════════ */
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

const root = document.documentElement, $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const reduce = matchMedia('(prefers-reduced-motion:reduce)').matches;
const KB = 1024, MB = 1024 * KB, GB = 1024 * MB;

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function fmtBytes(b){
  b = Number(b) || 0;
  if(b <= 0) return '0 B';
  const u = ['B','KB','MB','GB','TB'];
  const i = Math.min(u.length - 1, Math.floor(Math.log(b) / Math.log(1024)));
  return (b / Math.pow(1024, i)).toFixed(i >= 2 ? 1 : (i === 1 ? 0 : 0)) + ' ' + u[i];
}
function fmtSpeed(bps){ return (Number(bps) || 0) > 0 ? fmtBytes(bps) + '/s' : '0 B/s'; }
function fmtEta(j){
  if(j.status !== 'active' || !j.total || !j.speed || j.speed <= 0) return '—';
  const sec = Math.max(0, (j.total - j.downloaded) / j.speed);
  if(sec < 60) return Math.ceil(sec) + 's';
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return m < 60 ? `${m}m ${String(s).padStart(2,'0')}s` : `${Math.floor(m/60)}h ${String(m%60).padStart(2,'0')}m`;
}
function fmtTs(ts){
  if(!ts) return '—';
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
}
function parseEvData(raw){
  if(!raw) return {};
  if(typeof raw === 'object') return raw;
  try{ return JSON.parse(raw); }catch(_){ return {text:String(raw)}; }
}

/* ═════════════ State ═════════════ */
const state = {
  themeIdx: Math.max(0, Math.min(THEMES.length - 1, parseInt(localStorage.getItem('opendl_sg_theme') || '0', 10) || 0)),
  spotlight: localStorage.getItem('opendl_spotlight') === '1',
  polling: true,
  connected: false,
  authError: false,
  activeView: 'downloads',
  statusFilter: 'all',
  searchQuery: '',
  addMode: 'single',
  evFilter: 'all',
  mcpMode: 'stdio',
  selectedId: null,
  selectedDetail: null,
  jobs: [],
  stats: {total:0, active:0, queued:0, paused:0, completed:0, failed:0, canceled:0, downloading_bytes_per_sec:0, max_concurrent:4},
  queues: [],
  schedules: [],
  events: [],
  config: {
    download_dir: '', db: '', max_concurrent: 4, default_connections: 4,
    backend: 'auto', speed_limit: 0, auto_categorize: true,
    proxy_mode: 'system', proxy_url: '', duplicate_policy: 'smart',
    domain_limits: {}, domain_auth: {}, aria2c_available: false, ytdlp_available: false, version: '-'
  },
  throughput: new Array(48).fill(0),
  peakSpeed: 0,
  sessionBytes: 0,
  lastPollAt: performance.now(),
  visualPct: new Map(), // Smooth 60fps progress interpolation per job ID
  confirmCb: null
};

/* ═════════════ API Transport ═════════════ */
async function api(path, data=undefined){
  const headers = {'Content-Type':'application/json'};
  if(TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  const res = await fetch(path, {
    method: data !== undefined ? 'POST' : 'GET',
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
    state.connected = true; state.authError = false;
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

/* ═════════════ Theme System (Fast Variable Update) ═════════════ */
function applyTheme(idx, ripple=false, originEl=null){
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
    s.setProperty('--spec-base', '.55'); s.setProperty('--haze-base', '.32');
    s.setProperty('--sh-mid', 'rgba(30,40,65,.16)');
    s.setProperty('--rim-hi', 'rgba(255,255,255,.90)'); s.setProperty('--rim-soft', 'rgba(60,75,110,.16)');
    s.setProperty('--inset-bg', 'rgba(255,255,255,.55)'); s.setProperty('--input-bg', 'rgba(255,255,255,.82)');
    s.setProperty('--border-sub', 'rgba(30,40,70,.12)'); s.setProperty('--border-row', 'rgba(30,40,70,.08)');
    s.setProperty('--pill-bg', 'rgba(30,40,70,.08)'); s.setProperty('--row-hover', 'rgba(30,40,70,.06)');
    s.setProperty('--table-head', 'rgba(242,243,240,.96)');
    s.setProperty('--sb-thumb', 'rgba(40,55,95,.22)'); s.setProperty('--sb-thumb-hi', 'rgba(40,55,95,.42)');
  } else {
    s.setProperty('--spec-base', '.12'); s.setProperty('--haze-base', '.05');
    s.setProperty('--sh-mid', 'rgba(0,0,0,.52)');
    s.setProperty('--rim-hi', 'rgba(255,255,255,.20)'); s.setProperty('--rim-soft', 'rgba(255,255,255,.09)');
    s.setProperty('--inset-bg', 'rgba(4,7,16,.48)'); s.setProperty('--input-bg', 'rgba(3,6,14,.64)');
    s.setProperty('--border-sub', 'rgba(255,255,255,.09)'); s.setProperty('--border-row', 'rgba(255,255,255,.05)');
    s.setProperty('--pill-bg', 'rgba(255,255,255,.07)'); s.setProperty('--row-hover', 'rgba(255,255,255,.05)');
    s.setProperty('--table-head', 'rgba(12,17,32,.96)');
    s.setProperty('--sb-thumb', 'rgba(165,190,255,.18)'); s.setProperty('--sb-thumb-hi', 'rgba(165,190,255,.38)');
  }
  $('#themeShort').textContent = T.name.split(' ')[0];
  renderThemeGrid();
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

/* ═════════════ GPU-Composited Spotlight & Caustic Ripple ═════════════ */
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
document.addEventListener('pointerdown', e => {
  const btn = e.target.closest('button.glass');
  if(!btn || reduce) return;
  const r = btn.getBoundingClientRect(), ring = document.createElement('span');
  ring.className = 'ripple-ring';
  const sz = Math.max(r.width, r.height) * 0.72;
  ring.style.width = sz + 'px'; ring.style.height = sz + 'px';
  ring.style.left = (e.clientX - r.left) + 'px'; ring.style.top = (e.clientY - r.top) + 'px';
  btn.appendChild(ring); setTimeout(()=>ring.remove(), 500);
});

/* ═════════════ Toast & Confirm Modal ═════════════ */
let toastT, toastCb = null;
function toast(msg, act='OK', cb=null){
  $('#tMsg').textContent = msg; $('#tAct').textContent = act; toastCb = cb;
  $('#toast').classList.add('show');
  clearTimeout(toastT); toastT = setTimeout(()=>$('#toast').classList.remove('show'), 3600);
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

/* ═════════════ Renderers & Keyed Smooth Reconciliation ═════════════ */
function catIconId(j){
  const c = (j.category || '').toLowerCase();
  if(c === 'video') return 'i-video';
  if(c === 'music' || c === 'audio') return 'i-music';
  if(c === 'archive') return 'i-archive';
  if(c === 'image') return 'i-image';
  return 'i-file';
}

function renderCounts(){
  const s = state.stats, dls = state.jobs;
  const total = s.total ?? dls.length;
  const act = s.active ?? dls.filter(d=>d.status==='active').length;
  $('#cAll').textContent = total;
  $('#cActive').textContent = act;
  $('#bAll').textContent = total;
  $('#bAct').textContent = act;
  $('#bAct').style.display = act ? '' : 'none';
  $('#cQueued').textContent = s.queued ?? dls.filter(d=>d.status==='queued').length;
  $('#cPaused').textContent = s.paused ?? dls.filter(d=>d.status==='paused').length;
  $('#cDone').textContent = s.completed ?? dls.filter(d=>d.status==='completed').length;
  $('#cFailed').textContent = s.failed ?? dls.filter(d=>d.status==='failed').length;
  $('#cCanceled').textContent = s.canceled ?? dls.filter(d=>d.status==='canceled').length;
  $('#cQueues').textContent = state.queues.length;
  $('#cSched').textContent = state.schedules.length;
  $('#cEvents').textContent = state.events.length;
  updateHeaderMeta();
}

function updateHeaderMeta(){
  const labels = {
    all:'All Downloads', active:'Active Downloads', queued:'Queued',
    paused:'Paused', completed:'Completed', failed:'Failed', canceled:'Canceled'
  };
  const viewNames = {
    downloads: labels[state.statusFilter] || 'Downloads',
    queues:'Queues', schedules:'Schedules', events:'MCP & Events', settings:'Settings'
  };
  $('#viewTitle').textContent = viewNames[state.activeView] || 'OpenDL';
  const act = state.stats.active ?? 0;
  const spd = state.stats.downloading_bytes_per_sec ?? 0;
  const conc = state.stats.max_concurrent ?? state.config.max_concurrent ?? 4;
  $('#viewSub').textContent = state.connected
    ? `${act} active · ${fmtSpeed(spd)} · max conc ${conc}`
    : (state.authError ? 'Authorization required' : 'Reconnecting to daemon…');
}

function renderSpark(){
  const data = state.throughput, W = 220, H = 34, pad = 3;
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
  $('#compactSpd').textContent = curSpd >= MB ? (curSpd / MB).toFixed(1) + 'M' : (curSpd >= KB ? Math.round(curSpd / KB) + 'K' : '0');
  $('#peakLbl').textContent = 'Peak ' + fmtSpeed(state.peakSpeed);
  $('#sessLbl').textContent = fmtBytes(state.sessionBytes);
  const cap = Number(state.config.speed_limit) || 0;
  $('#capBadge').textContent = cap > 0 ? 'Cap ' + fmtSpeed(cap) : 'Unlimited';
}

let wavePhase = 0;
function wavePath(pct, active){
  const W = 180, hx = Math.max(3, Math.min(W - 2, (pct / 100) * W));
  if(!active || reduce) return `M 2 7 L ${hx.toFixed(1)} 7`;
  let d = 'M 2 7';
  for(let x = 2; x <= hx; x += 3){
    const taper = Math.min(1, (x - 2) / 10);
    d += ` L ${x} ${(7 + 2.3 * taper * Math.sin(x * 0.42 + wavePhase)).toFixed(2)}`;
  }
  return d;
}

function strokeColorFor(status, fileMissing){
  if(status === 'completed' && fileMissing) return 'var(--amb-acc)';
  if(status === 'completed') return 'var(--eme-acc)';
  if(status === 'failed') return 'var(--cor-acc)';
  if(status === 'paused') return 'var(--vio-acc)';
  if(status === 'canceled') return 'var(--surf-acc)';
  return 'var(--cya-acc)';
}

function originTagHtml(j){
  const meta = j.meta && typeof j.meta === 'object' ? j.meta : {};
  if(meta.origin === 'mcp') return `<span class="origin-tag mcp">MCP · ${esc(meta.actor || 'agent')}</span>`;
  if(meta.origin === 'human') return `<span class="origin-tag human">${esc(meta.actor || 'Web UI')}</span>`;
  return `<span class="origin-tag sys">OpenDL</span>`;
}

function prioLabelFor(p){
  const v = Number(p) || 0;
  if(v > 0) return 'High';
  if(v < 0) return 'Low';
  return 'Normal';
}
function prioTagHtml(j){
  const v = Number(j.priority) || 0;
  if(v > 0) return '<span class="prio-tag p-high">▲ High</span>';
  if(v < 0) return '<span class="prio-tag p-low">▽ Low</span>';
  return '';
}

function buildRowActionsHtml(j){
  const st = j.status;
  const isAct = st === 'active', isPaused = st === 'paused', isQueued = st === 'queued';
  const isMissing = st === 'completed' && Boolean(j.file_missing);
  const canPause = isAct || isQueued;
  const canResume = isPaused;
  const canPrioNow = isQueued || isPaused;
  const canRetry = st === 'failed' || st === 'canceled' || isMissing;
  const canCancel = isAct || isQueued || isPaused;
  const retryTitle = isMissing ? 'File missing — Re-download' : 'Retry';
  return `
    ${canPrioNow ? `<button class="ico-btn" type="button" data-act="prioritize_now" data-id="${esc(j.id)}" title="Download First (High Priority)"><svg class="i"><use href="#i-prio-up"/></svg></button>` : ''}
    ${canPause ? `<button class="ico-btn" type="button" data-act="pause" data-id="${esc(j.id)}" title="Pause"><svg class="i"><use href="#i-pause"/></svg></button>` : ''}
    ${canResume ? `<button class="ico-btn" type="button" data-act="resume" data-id="${esc(j.id)}" title="Resume"><svg class="i"><use href="#i-play"/></svg></button>` : ''}
    ${canRetry ? `<button class="ico-btn" type="button" data-act="retry" data-id="${esc(j.id)}" title="${retryTitle}"><svg class="i"><use href="#i-retry"/></svg></button>` : ''}
    ${canCancel ? `<button class="ico-btn" type="button" data-act="cancel" data-id="${esc(j.id)}" title="Cancel"><svg class="i"><use href="#i-stop"/></svg></button>` : ''}
    <button class="ico-btn" type="button" data-act="inspect" data-id="${esc(j.id)}" title="Inspect"><svg class="i"><use href="#i-info"/></svg></button>
    <button class="ico-btn danger" type="button" data-act="delete" data-id="${esc(j.id)}" title="Remove"><svg class="i"><use href="#i-trash"/></svg></button>
  `;
}

function createJobRow(j){
  const tr = document.createElement('tr');
  tr.className = 'dl-row entering';
  tr.dataset.id = j.id;
  tr.innerHTML = `
    <td>
      <div class="file-cell">
        <div class="file-ico"><svg class="i"><use href="#${catIconId(j)}"/></svg></div>
        <div class="file-meta">
          <div class="file-name"></div>
          <div class="file-sub"></div>
          <div class="file-err" style="display:none"></div>
        </div>
      </div>
    </td>
    <td><span class="status-pill"></span></td>
    <td class="prog-cell">
      <div class="prog-top"><span class="mono js-pct">0.0%</span><span class="mono js-done" style="opacity:.68">0 B</span></div>
      <div class="prog-track">
        <svg viewBox="0 0 180 14" preserveAspectRatio="none">
          <line x1="2" y1="7" x2="178" y2="7" stroke="currentColor" stroke-opacity=".14" stroke-width="3" stroke-linecap="round"/>
          <path class="dl-wave" fill="none" stroke-width="3" stroke-linecap="round"/>
        </svg>
      </div>
    </td>
    <td class="mono js-spd"></td>
    <td class="mono js-size" style="opacity:.82"></td>
    <td class="mono js-eta" style="opacity:.72"></td>
    <td><div class="row-acts"></div></td>
  `;
  setTimeout(() => tr.classList.remove('entering'), 380);
  patchJobRow(tr, j);
  return tr;
}

function patchJobRow(tr, j){
  tr.classList.toggle('selected', state.selectedId === j.id);
  const name = j.filename || j.url || j.id;
  const nameEl = tr.querySelector('.file-name');
  if(nameEl.textContent !== name){ nameEl.textContent = name; nameEl.title = j.url || name; }

  const icoUse = tr.querySelector('.file-ico use');
  const wantIco = '#' + catIconId(j);
  if(icoUse.getAttribute('href') !== wantIco) icoUse.setAttribute('href', wantIco);

  const subKey = `${j.queue}|${j.priority||0}|${j.connections}|${j.backend}|${j.category||''}|${(j.meta&&j.meta.origin)||''}`;
  if(tr.dataset.subKey !== subKey){
    tr.dataset.subKey = subKey;
    const cat = j.category ? `<span class="cat-tag">${esc(j.category)}</span>` : '';
    tr.querySelector('.file-sub').innerHTML = `${originTagHtml(j)}${prioTagHtml(j)}${cat}<span>${esc(j.queue)}</span><span>· ${esc(j.connections)}x · ${esc(j.backend)}</span>`;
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

  const targetPct = Math.min(100, Math.max(0, Number(j.progress) || 0));
  if(!state.visualPct.has(j.id)) state.visualPct.set(j.id, targetPct);
  const visPct = state.visualPct.get(j.id);
  tr.querySelector('.js-pct').textContent = targetPct.toFixed(1) + '%';
  tr.querySelector('.js-done').textContent = fmtBytes(j.downloaded);

  const wave = tr.querySelector('.dl-wave');
  wave.dataset.wid = j.id;
  wave.setAttribute('stroke', strokeColorFor(j.status, isMissing));
  if(j.status !== 'active'){
    state.visualPct.set(j.id, targetPct);
    wave.setAttribute('d', wavePath(targetPct, false));
  } else {
    wave.setAttribute('d', wavePath(visPct, true));
  }

  const isAct = j.status === 'active';
  const spdCell = tr.querySelector('.js-spd');
  spdCell.style.color = isAct ? 'var(--cya-acc)' : 'inherit';
  spdCell.style.opacity = isAct ? '1' : '.45';
  spdCell.textContent = isAct && j.speed > 0 ? fmtSpeed(j.speed) : '—';

  tr.querySelector('.js-size').textContent = j.total > 0 ? fmtBytes(j.total) : '—';
  tr.querySelector('.js-eta').textContent = fmtEta(j);

  const actKey = j.status + (isMissing ? ':missing' : '');
  if(tr.dataset.actStatus !== actKey){
    tr.dataset.actStatus = actKey;
    tr.querySelector('.row-acts').innerHTML = buildRowActionsHtml(j);
  }
}

function renderDownloads(){
  const q = state.searchQuery.trim().toLowerCase();
  const list = state.jobs.filter(j => {
    if(state.statusFilter !== 'all' && j.status !== state.statusFilter) return false;
    if(q){
      const actor = j.meta && j.meta.actor ? j.meta.actor : '';
      const hay = `${j.filename||''} ${j.url||''} ${j.id} ${j.queue} ${j.category||''} ${actor}`.toLowerCase();
      if(!hay.includes(q)) return false;
    }
    return true;
  });

  const emptyEl = $('#dlEmpty');
  emptyEl.style.display = list.length ? 'none' : 'flex';
  if(!list.length){
    $('#dlEmptyMsg').textContent = state.jobs.length ? 'No downloads match this filter.' : 'No downloads yet.';
  }

  const tbody = $('#dlBody');
  const existing = new Map();
  for(const r of tbody.children){
    if(r.dataset && r.dataset.id) existing.set(r.dataset.id, r);
  }

  const keepIds = new Set(list.map(j => j.id));
  for(const [id, r] of existing){
    if(!keepIds.has(id)) r.remove();
  }
  const allIds = new Set(state.jobs.map(j => j.id));
  for(const id of state.visualPct.keys()){
    if(!allIds.has(id)) state.visualPct.delete(id);
  }

  list.forEach((j, idx) => {
    let row = existing.get(j.id);
    if(row){
      patchJobRow(row, j);
    } else {
      row = createJobRow(j);
    }
    const atIdx = tbody.children[idx];
    if(atIdx !== row) tbody.insertBefore(row, atIdx || null);
  });
}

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
          <button class="glass c-surface tb-btn" style="height:30px;padding:0 10px;font-size:11.5px" data-qact="pause" data-qname="${esc(q.name)}" type="button">Pause Pool</button>
          <button class="glass c-emerald tb-btn" style="height:30px;padding:0 10px;font-size:11.5px" data-qact="resume" data-qname="${esc(q.name)}" type="button">Resume Pool</button>
          <button class="glass c-indigo tb-btn" style="height:30px;padding:0 10px;font-size:11.5px" data-qact="edit" data-qname="${esc(q.name)}" type="button">Edit</button>
          ${!isDef ? `<button class="glass c-coral tb-btn" style="height:30px;padding:0 10px;font-size:11.5px" data-qact="rm" data-qname="${esc(q.name)}" type="button">Delete</button>` : ''}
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

function renderEvents(){
  const list = state.events.filter(e => {
    const t = (e.type || '').toLowerCase();
    if(state.evFilter === 'job') return t.startsWith('job.');
    if(state.evFilter === 'schedule') return t.startsWith('schedule.');
    if(state.evFilter === 'error') return t.includes('fail') || t.includes('error');
    return true;
  });
  $('#evEmpty').style.display = list.length ? 'none' : 'flex';
  $('#eventList').innerHTML = list.map(e => {
    const d = parseEvData(e.data);
    const detail = d.error ? `err=${d.error}` : (Object.keys(d).length ? JSON.stringify(d) : '');
    const isErr = (e.type || '').includes('fail') || (e.type || '').includes('error');
    const tagCls = isErr ? 'mcp' : ((e.type || '').startsWith('schedule') ? 'sys' : 'human');
    return `
      <div class="event-row">
        <div style="display:flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap">
          <span class="origin-tag ${tagCls}">${esc(e.type)}</span>
          ${e.job_id ? `<span class="mono" style="font-size:11.5px;opacity:.7">${esc(e.job_id)}</span>` : ''}
          ${e.queue ? `<span class="cat-tag">${esc(e.queue)}</span>` : ''}
          ${detail ? `<span class="mono" style="font-size:12px;opacity:.85;word-break:break-all">${esc(detail)}</span>` : ''}
        </div>
        <span class="mono" style="font-size:11.5px;opacity:.55">${esc(fmtTs(e.time))}</span>
      </div>`;
  }).join('');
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

  $('#tokenInput').value = TOKEN;
  renderMcpSnippet();
  renderDomainRules();
}

function renderMcpSnippet(){
  const dir = state.config.download_dir || '~/Downloads';
  const db = state.config.db || 'opendl.db';
  if(state.mcpMode === 'http'){
    const obj = {
      mcpServers: {
        opendl: {
          command: 'opendl-mcp',
          args: ['--http', '--port', '8000', '--root', dir, '--db', db],
          env: { OPENDL_MCP_TOKEN: '<OPENDL_MCP_TOKEN>' }
        }
      }
    };
    $('#mcpSnippet').textContent = JSON.stringify(obj, null, 2);
  } else {
    const obj = {
      mcpServers: {
        opendl: {
          command: 'opendl-mcp',
          args: ['--root', dir, '--db', db, '--protocol', 'legacy']
        }
      }
    };
    $('#mcpSnippet').textContent = JSON.stringify(obj, null, 2);
  }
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
}

/* ═════════════ Navigation & Modals ═════════════ */
function navigate(view, filter=null){
  state.activeView = view;
  if(filter !== null) state.statusFilter = filter;
  $$('.nav-item, #navSettingsBtn').forEach(b => {
    const isMatch = b.dataset.nav === view && (view !== 'downloads' || b.dataset.filter === state.statusFilter);
    b.classList.toggle('active', isMatch);
  });
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + view));
  const isDl = view === 'downloads';
  $('#searchBox').style.display = isDl ? 'flex' : 'none';
  $('#pauseAllBtn').style.display = isDl ? 'inline-flex' : 'none';
  $('#resumeAllBtn').style.display = isDl ? 'inline-flex' : 'none';
  $('#cancelAllBtn').style.display = isDl ? 'inline-flex' : 'none';
  $('#purgeDoneBtn').style.display = isDl ? 'inline-flex' : 'none';
  setMobileMenu(false);
  updateHeaderMeta();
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

function openAddModal(){
  SFX.tap(640);
  populateQueueSelects();
  $('#optDir').value = state.config.download_dir || '';
  $('#optSegs').value = String(state.config.default_connections || 4);
  $('#addModal').classList.add('open');
  setTimeout(() => (state.addMode === 'single' ? $('#urlInput') : $('#batchArea')).focus(), 120);
}
function closeModal(id){ $('#' + id).classList.remove('open'); }
$('#openAddBtn').addEventListener('click', openAddModal);
$('#emptyAddBtn').addEventListener('click', openAddModal);
$$('[data-close]').forEach(b => b.addEventListener('click', () => closeModal(b.dataset.close)));
$$('.modal-wrap').forEach(wrap => wrap.addEventListener('pointerdown', e => {
  if(e.target === wrap) wrap.classList.remove('open');
}));

$$('.seg-tab').forEach(t => t.addEventListener('click', () => {
  SFX.tap(600);
  state.addMode = t.dataset.addmode;
  $$('.seg-tab').forEach(x => x.classList.toggle('active', x === t));
  $('#addSinglePane').style.display = state.addMode === 'single' ? 'block' : 'none';
  $('#addBatchPane').style.display = state.addMode === 'batch' ? 'block' : 'none';
}));

$('#toggleAddAdvBtn').addEventListener('click', () => {
  SFX.tap(560);
  const p = $('#addAdvPane');
  const open = p.classList.toggle('open');
  $('#toggleAddAdvBtn').textContent = (open ? '▾ ' : '▸ ') + 'Advanced Options (backend, checksum, priority, extract…)';
});

async function submitAddDownload(){
  const urls = state.addMode === 'single'
    ? ($('#urlInput').value.trim() ? [$('#urlInput').value.trim()] : [])
    : $('#batchArea').value.split(/\r?\n/).map(s=>s.trim()).filter(s => s && !s.startsWith('#'));
  if(!urls.length){ toast('Enter at least one URL'); return; }

  const payload = {
    urls,
    queue: $('#optQueue').value || 'default',
    connections: Math.max(1, parseInt($('#optSegs').value, 10) || 4),
    speed_limit: Math.max(0, parseInt($('#optLimit').value, 10) || 0),
    on_duplicate: ($('#optOnDup') && $('#optOnDup').value) || 'policy',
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
      msg = parts.join(', ') || `Processed ${items.length} downloads`;
    } else {
      msg = `Queued ${added ? (added.filename || 'download') : 'download'}`;
      if(added && added.duplicate){
        const act = added.duplicate_action || 'existing';
        const lbl = added.filename || added.id;
        if(act === 'resumed' || act === 'resumed_existing' || act === 'retrying_existing') msg = `Resuming existing: ${lbl}`;
        else if(act === 'existing_active' || act === 'existing_queued' || act === 'already_active' || act === 'already_queued') msg = `Already in queue: ${lbl}`;
        else if(act === 'already_completed' || act.startsWith('existing_') || act.startsWith('skipped_')) msg = `Already exists (skipped): ${lbl}`;
        else if(act === 'renamed_duplicate') msg = `Renamed duplicate: ${lbl}`;
        else if(act === 'overwrote_existing') msg = `Overwriting: ${lbl}`;
      }
    }
    toast(
      msg,
      added ? 'Inspect' : 'OK',
      added ? () => openInspector(added.id) : null
    );
  }catch(e){ toast(e.message); }
}
$('#confirmAddBtn').addEventListener('click', submitAddDownload);
$('#urlInput').addEventListener('keydown', e => { if(e.key === 'Enter'){ e.preventDefault(); submitAddDownload(); } });

/* ═════════════ Slide-Over Transfer Inspector (Real Segments + Controls) ═════════════ */
function renderInspectorData(j){
  if(!j) return;
  const title = j.filename || j.url || j.id;
  if($('#drTitle').textContent !== title) $('#drTitle').textContent = title;

  const segs = Array.isArray(j.segments) && j.segments.length
    ? j.segments
    : [Math.min(100, Math.max(0, Number(j.progress) || 0))];
  const lbl = `${segs.length} segment${segs.length > 1 ? 's' : ''} · ${j.connections || 4}x`;
  if($('#drSegLbl').textContent !== lbl) $('#drSegLbl').textContent = lbl;

  const cg = $('#drChunks');
  if(cg.children.length !== segs.length){
    cg.innerHTML = segs.map(c => `<div class="chunk" title="${Number(c).toFixed(1)}%"><i style="--w:${Number(c).toFixed(1)}%"></i></div>`).join('');
  } else {
    segs.forEach((c, idx) => {
      const box = cg.children[idx];
      const pctStr = Number(c).toFixed(1) + '%';
      box.title = pctStr;
      box.firstElementChild.style.setProperty('--w', pctStr);
    });
  }

  const meta = j.meta && typeof j.meta === 'object' ? j.meta : {};
  const isMissing = j.status === 'completed' && Boolean(j.file_missing);
  const originTxt = meta.origin === 'mcp' ? `MCP Agent (${meta.actor || 'opendl-mcp'})` : (meta.origin === 'human' ? 'Human (Web UI)' : 'OpenDL');
  const kvRows = [
    ['ID', j.id],
    ['Status', isMissing ? 'completed (file missing on disk)' : j.status],
    ['Origin', originTxt],
    ['Queue / Priority', `${j.queue} · ${j.priority_label || prioLabelFor(j.priority)}`],
    ['Engine', `${j.backend} (${j.protocol})`],
    ...(j.category ? [['Category', j.category]] : []),
    ['Save Path', j.dest || '—'],
    ['Transferred', `${fmtBytes(j.downloaded)} / ${j.total ? fmtBytes(j.total) : '?'} (${(j.progress||0).toFixed(1)}%)`],
    ...(j.status === 'active' ? [['Speed / ETA', `${fmtSpeed(j.speed)} · ETA ${fmtEta(j)}`]] : []),
    ...(j.status === 'completed' && j.duration ? [['Duration', `${j.duration < 60 ? j.duration.toFixed(1) + 's' : Math.round(j.duration) + 's'}`]] : []),
    ...(j.status === 'completed' && j.avg_speed ? [['Avg Speed', fmtSpeed(j.avg_speed)]] : []),
    ...(j.speed_limit ? [['Speed Cap', fmtSpeed(j.speed_limit)]] : []),
    ...(j.checksum ? [['Checksum', `${j.checksum_type}: ${j.checksum}`]] : []),
    ...(j.status === 'failed' && j.retry_count ? [['Retries', String(j.retry_count)]] : []),
    ...(j.error ? [['Error', j.error]] : []),
    ['URL', j.url]
  ];
  $('#drMeta').innerHTML = kvRows.map(([k, v]) => {
    const style = (k === 'Error' && j.error) ? ' style="color:var(--cor-acc)"' : (k === 'Status' && isMissing ? ' style="color:var(--amb-acc)"' : '');
    return `<div class="kv"><span>${esc(k)}</span><span class="mono"${style}>${esc(v)}</span></div>`;
  }).join('');

  if($('#drawer').dataset.jobId !== j.id){
    $('#drawer').dataset.jobId = j.id;
    $('#drLimitKB').value = j.speed_limit ? Math.round(j.speed_limit / KB) : 0;
    populateQueueSelects();
    $('#drEditQueue').value = j.queue || 'default';
    const pv = Number(j.priority) || 0;
    $('#drEditPrio').value = pv > 0 ? '1' : (pv < 0 ? '-1' : '0');
    $('#drChecksumBox').style.display = 'none';
  }

  const st = j.status;
  const toggleBtn = $('#drToggleBtn');
  if(st === 'active' || st === 'queued'){
    toggleBtn.style.display = 'inline-flex'; toggleBtn.textContent = 'Pause';
  } else if(st === 'paused'){
    toggleBtn.style.display = 'inline-flex'; toggleBtn.textContent = 'Resume';
  } else {
    toggleBtn.style.display = 'none';
  }
  $('#drPrioNowBtn').style.display = (st === 'queued' || st === 'paused') ? 'inline-flex' : 'none';
  const retryBtn = $('#drRetryBtn');
  retryBtn.style.display = (st === 'failed' || st === 'canceled' || isMissing) ? 'inline-flex' : 'none';
  retryBtn.textContent = isMissing ? 'Re-download' : 'Retry';
  $('#drVerifyBtn').style.display = (st === 'completed' && !isMissing) ? 'inline-flex' : 'none';
  $('#drCancelBtn').style.display = (st === 'active' || st === 'queued' || st === 'paused') ? 'inline-flex' : 'none';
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
  const j = state.jobs.find(x => x.id === id) || state.selectedDetail;
  if(j) renderInspectorData(j);
  $('#drawerBg').classList.add('open');
  $('#drawer').classList.add('open');
  $('#drawer').setAttribute('aria-hidden', 'false');
  renderDownloads();
  await fetchInspectorDetail(id);
}

function closeInspector(){
  state.selectedId = null;
  state.selectedDetail = null;
  delete $('#drawer').dataset.jobId;
  $('#drawerBg').classList.remove('open');
  $('#drawer').classList.remove('open');
  $('#drawer').setAttribute('aria-hidden', 'true');
  renderDownloads();
}
$('#drClose').addEventListener('click', closeInspector);
$('#drawerBg').addEventListener('click', closeInspector);

/* ═════════════ Job & Toolbar Operations ═════════════ */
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

$('#dlBody').addEventListener('click', e => {
  const actBtn = e.target.closest('[data-act]'), row = e.target.closest('.dl-row');
  if(!row) return;
  const id = (actBtn || row).dataset.id;
  if(!actBtn){ SFX.glide(); openInspector(id); return; }
  e.stopPropagation();
  const act = actBtn.dataset.act;
  if(act === 'inspect'){ SFX.glide(); openInspector(id); }
  else jobAction(act, id);
});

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
$('#drCopyBtn').addEventListener('click', () => {
  const j = state.selectedDetail || state.jobs.find(x => x.id === state.selectedId);
  if(j) copyText(j.url, 'URL');
});

$('#drApplyLimitBtn').addEventListener('click', async () => {
  if(!state.selectedId) return;
  const kb = Math.max(0, parseInt($('#drLimitKB').value, 10) || 0);
  try{
    await api('/api/limit', {id: state.selectedId, bytes_per_sec: kb * KB});
    SFX.tap(620);
    toast(kb > 0 ? `Per-file cap: ${kb} KB/s` : 'Per-file speed cap removed');
    await pollNow();
    await fetchInspectorDetail(state.selectedId);
  }catch(e){ toast(e.message); }
});

$('#drSaveEditBtn').addEventListener('click', async () => {
  if(!state.selectedId) return;
  try{
    await api('/api/job_edit', {
      id: state.selectedId,
      queue: $('#drEditQueue').value,
      priority: parseInt($('#drEditPrio').value, 10) || 0
    });
    SFX.tap(650);
    toast('Job updated');
    await pollNow();
    await fetchInspectorDetail(state.selectedId);
  }catch(e){ toast(e.message); }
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

/* Bulk Toolbar */
$('#filterInput').addEventListener('input', e => { state.searchQuery = e.target.value; renderDownloads(); });
$('#pauseAllBtn').addEventListener('click', async () => {
  try{ const r = await api('/api/pause_all', {}); SFX.tap(460); toast(`Paused ${r.count || 0} transfer(s)`); await pollNow(); }
  catch(e){ toast(e.message); }
});
$('#resumeAllBtn').addEventListener('click', async () => {
  try{ const r = await api('/api/resume_all', {}); SFX.tap(680); toast(`Resumed ${r.count || 0} transfer(s)`); await pollNow(); }
  catch(e){ toast(e.message); }
});
$('#cancelAllBtn').addEventListener('click', () => {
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
  openConfirm({
    title: 'Purge Finished Records',
    msg: 'Remove all completed, failed, and canceled entries from the download list.',
    checkLabel: 'Also delete downloaded files from disk',
    checkDefault: false,
    okText: 'Purge',
    onOk: async (remove_files) => {
      try{ const r = await api('/api/purge_completed', {remove_files}); SFX.tap(480); toast(`Purged ${r.count || 0} record(s)`); await pollNow(); }
      catch(e){ toast(e.message); }
    }
  });
});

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
  $('#qOnSuccess').value = q && q.on_success ? q.on_success : '';
  $('#qOnStop').value = q && q.on_stop ? q.on_stop : '';
  $('#queueModal').classList.add('open');
}
$('#addQueueBtn').addEventListener('click', () => openQueueModal(null));
$('#qForm').addEventListener('submit', async e => {
  e.preventDefault();
  const name = $('#qName').value.trim();
  if(!name) return;
  try{
    await api('/api/queue_add', {
      name,
      concurrency: Math.max(1, parseInt($('#qConc').value, 10) || 4),
      priority: parseInt($('#qPriority').value, 10) || 0,
      speed_limit: Math.max(0, (parseInt($('#qLimitKB').value, 10) || 0) * KB),
      default_dir: $('#qDir').value.trim() || null,
      on_success: $('#qOnSuccess').value.trim() || null,
      on_stop: $('#qOnStop').value.trim() || null
    });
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

/* Settings & Quick Controls */
$('#themeGrid').addEventListener('click', e => {
  const sw = e.target.closest('[data-tidx]'); if(!sw) return;
  SFX.chime(); applyTheme(parseInt(sw.dataset.tidx, 10), true, sw);
});
function cycleTheme(){
  const prev = state.themeIdx, next = (state.themeIdx + 1) % THEMES.length;
  SFX.chime(); applyTheme(next, true, $('#quickThemeBtn'));
  toast(`Theme · ${THEMES[next].name}`, 'Undo', () => { SFX.chime(); applyTheme(prev, true, $('#quickThemeBtn')); });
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
$('#miniSpeedCard').addEventListener('click', () => {
  const cur = Number(state.config.speed_limit) || 0;
  const next = cur > 0 ? 0 : 12 * MB;
  SFX.tap(next ? 480 : 700);
  updateConfig({speed_limit: next}, next ? 'Eco speed cap: 12 MB/s' : 'Speed cap lifted');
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
  updateConfig({proxy_mode: 'custom', proxy_url: pu}, pu ? `Proxy set to ${pu}` : 'Custom proxy cleared');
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

/* Token, Auth Modal & Daemon Stop */
function saveAndConnectToken(raw){
  TOKEN = (raw || '').trim();
  localStorage.setItem('opendl_token', TOKEN);
  $('#tokenInput').value = TOKEN;
  $('#authTokenInput').value = TOKEN;
  pollAll();
}
$('#openAuthBtn').addEventListener('click', () => { $('#authTokenInput').value = TOKEN; $('#authModal').classList.add('open'); setTimeout(()=>$('#authTokenInput').focus(), 100); });
$('#retryConnBtn').addEventListener('click', () => { SFX.tap(600); pollAll(); });
$('#tokenForm').addEventListener('submit', e => {
  e.preventDefault();
  SFX.chime();
  closeModal('authModal');
  saveAndConnectToken($('#authTokenInput').value);
});
$('#applyTokenBtn').addEventListener('click', () => { SFX.chime(); saveAndConnectToken($('#tokenInput').value); toast('Token saved & reconnecting'); });
$('#toggleTokVisBtn').addEventListener('click', () => {
  const inp = $('#tokenInput');
  const show = inp.type === 'password';
  inp.type = show ? 'text' : 'password';
  $('#toggleTokVisBtn').textContent = show ? 'Hide' : 'Show';
});
$('#copyTokenBtn').addEventListener('click', () => copyText($('#tokenInput').value || TOKEN, 'Bearer token'));
let tokenRotating = false;
$('#rotateTokenBtn').addEventListener('click', async () => {
  if(tokenRotating) return;
  tokenRotating = true;
  try {
    const r = await api('/api/token_rotate', {});
    if (r && r.token) {
      TOKEN = r.token;
      try { localStorage.setItem('opendl_token', r.token); } catch (_) {}
      $('#tokenInput').value = r.token;
      if (typeof renderMcpSnippet === 'function') renderMcpSnippet();
      SFX.chime();
      toast('Bearer token rotated & saved');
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
    ['addModal','queueModal','schedModal','authModal','confirmModal'].forEach(closeModal);
    closeInspector();
    setMobileMenu(false);
  }
  const tag = document.activeElement ? document.activeElement.tagName : '';
  if(tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if(e.key === 'n' || e.key === 'N'){ e.preventDefault(); openAddModal(); }
  else if(e.key === 'g' || e.key === 'G'){ cycleTheme(); }
  else if(e.key === 's' || e.key === 'S'){ SFX.tap(580); navigate('settings'); }
  else if(e.key === 'f' || e.key === 'F'){ e.preventDefault(); toggleFullscreen(); }
  else if(e.key === '[' || e.key === 'b' || e.key === 'B'){ toggleSidebarCollapse(); }
  else if(e.key === '/'){ e.preventDefault(); navigate('downloads', state.statusFilter); $('#filterInput').focus(); }
});

/* ═════════════ Live Polling & 60fps Wave/Progress Interpolation ═════════════ */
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
    if(r.ok){ state.events = r.data || []; if(state.activeView==='events') renderEvents(); renderCounts(); }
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
  const s = `${stats.total||0}:${stats.active||0}:${stats.queued||0}:${stats.paused||0}:${stats.completed||0}:${stats.failed||0}:${stats.canceled||0}:${stats.downloading_bytes_per_sec||0}:${stats.max_concurrent||0}`;
  const j = jobs.map(x => `${x.id}:${x.status}:${x.downloaded}:${x.total}:${x.speed}:${x.error||''}:${x.filename||''}:${x.connections}:${x.queue||''}:${x.priority||0}:${x.backend||''}:${x.category||''}:${x.speed_limit||0}`).join('|');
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
    state.stats = data.stats || state.stats;
    state.jobs = (data.jobs || []).slice().sort((a, b) => (b.created || 0) - (a.created || 0));
    if(data.config) Object.assign(state.config, data.config);

    const nowPerf = performance.now();
    const dtSec = Math.min(5, Math.max(0.05, (nowPerf - state.lastPollAt) / 1000));
    state.lastPollAt = nowPerf;
    const spd = Number(state.stats.downloading_bytes_per_sec) || 0;
    state.sessionBytes += spd * dtSec;
    if(spd > state.peakSpeed) state.peakSpeed = spd;
    const prevSpd = state.throughput[state.throughput.length - 1] || 0;
    state.throughput.push(spd);
    if(state.throughput.length > 48) state.throughput.shift();

    const sig = _snapSig(state.stats, state.jobs);
    const changed = sig !== lastPollSig;
    lastPollSig = sig;

    if(changed){
      renderCounts();
      if(state.activeView === 'downloads') renderDownloads();
      else if(state.activeView === 'queues') renderQueues();
    }
    if(changed || spd > 0 || prevSpd > 0){
      renderSpark();
    }
    ensureWaveLoop();

    if(data.selected && state.selectedId === data.selected.id){
      state.selectedDetail = data.selected;
      renderInspectorData(data.selected);
    } else if(state.selectedId && !data.selected && !state.jobs.some(x => x.id === state.selectedId)){
      closeInspector();
    }
  }catch(e){
    setConnState(e.code === 401 ? 'auth' : 'offline', e.message);
    updateHeaderMeta();
  }finally{
    pollingInFlight = false;
  }
}

async function pollAll(){
  await pollNow();
  if(state.connected){
    await Promise.all([refreshConfig(), refreshQueues(), refreshSchedules(), refreshEvents()]);
  }
}

let pollTimer = null;
function schedulePoll(){
  clearTimeout(pollTimer);
  const hasActive = (state.stats.active || 0) > 0;
  const delay = document.hidden ? 3000 : (hasActive ? 650 : 1400);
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
  if(!_shouldRunWave()){
    waveRafId = null;
    return;
  }
  wavePhase -= 0.14;
  for(const j of state.jobs){
    if(j.status === 'active'){
      const target = Math.min(100, Math.max(0, Number(j.progress) || 0));
      const cur = state.visualPct.get(j.id) ?? target;
      const next = cur + (target - cur) * 0.18;
      state.visualPct.set(j.id, next);
      const path = document.querySelector(`.dl-wave[data-wid="${CSS.escape(j.id)}"]`);
      if(path) path.setAttribute('d', wavePath(next, true));
    }
  }
  waveRafId = requestAnimationFrame(animWave);
}

/* ═════════════ Boot ═════════════ */
applyTheme(state.themeIdx, false);
applySpotlight(state.spotlight);
$('#swAudio').classList.toggle('on', SFX.isEnabled());
renderCounts();
renderSpark();
renderMcpSnippet();
pollAll().then(() => { schedulePoll(); ensureWaveLoop(); });