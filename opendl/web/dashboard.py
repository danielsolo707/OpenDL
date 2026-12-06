"""Interactive Dark Sea Glass Web Dashboard for OpenDL daemon (zero extra deps). Served at `GET /`."""
from __future__ import annotations

DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>OpenDL — Sea Glass Control Center</title>
<style>
/* ═════════════ Motion, Depth & GPU-Friendly Variables ═════════════ */
:root {
  --spring-snap:linear(0, 0.0256, 0.0908, 0.181, 0.2845, 0.3924, 0.4982, 0.5973, 0.687, 0.7657, 0.8327, 0.8883, 0.933, 0.9679, 0.9942, 1.0131, 1.0258, 1.0336, 1.0375, 1.0384, 1.0372, 1.0346, 1.031, 1.027, 1.0228, 1.0188, 1.015, 1.0116, 1.0087, 1.0061, 1.0041, 1.0024, 1.0011, 1.0001, 0.9994, 0.999, 1);
  --spring-pop:linear(0, 0.0528, 0.1847, 0.3595, 0.5471, 0.7252, 0.8787, 0.9995, 1.0851, 1.1372, 1.1604, 1.1608, 1.145, 1.1194, 1.0894, 1.0591, 1.0319, 1.0094, 0.9925, 0.9813, 0.9752, 0.9734, 0.9748, 0.9783, 0.9829, 0.9879, 0.9926, 0.9967, 0.9999, 1.0022, 1.0036, 1.0043, 1.0043, 1.0039, 1.0032, 1.0024, 1);
  --spring-soft:linear(0, 0.018, 0.064, 0.1284, 0.2036, 0.2839, 0.3651, 0.4441, 0.5189, 0.5882, 0.6513, 0.7078, 0.7577, 0.8013, 0.8389, 0.871, 0.8981, 0.9207, 0.9395, 0.9548, 0.9672, 0.9771, 0.9848, 0.9908, 0.9954, 0.9988, 1.0013, 1.0029, 1.004, 1.0047, 1.005, 1.005, 1.0049, 1.0046, 1.0043, 1.0039, 1);
  --spring-wob:linear(0, 0.0907, 0.311, 0.5851, 0.8503, 1.0638, 1.204, 1.2683, 1.2678, 1.2215, 1.1507, 1.0747, 1.0081, 0.9596, 0.9321, 0.9243, 0.9318, 0.9488, 0.9696, 0.9895, 1.0055, 1.0158, 1.0204, 1.0202, 1.0165, 1.0111, 1.0054, 1.0004, 0.9968, 0.9948, 0.9943, 0.9949, 0.9962, 0.9978, 0.9993, 1.0005, 1);
  --t-snap:.26s; --t-pop:.34s; --t-soft:.30s; --t-wob:.40s;
  --out:cubic-bezier(.16,1,.3,1); --in:cubic-bezier(.5,0,.75,0); --io:cubic-bezier(.65,0,.35,1);

  --bg:#070a12;
  --bg-glow:rgba(105,118,255,.13);
  --bg-glow2:rgba(34,211,238,.08);
}
@supports not (transition-timing-function:linear(0,1)){
  :root{
    --spring-snap:cubic-bezier(.3,1.2,.5,1);
    --spring-pop:cubic-bezier(.34,1.5,.64,1);
    --spring-soft:cubic-bezier(.22,1,.36,1);
    --spring-wob:cubic-bezier(.34,1.8,.64,1);
  }
}

*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent;scrollbar-width:thin;scrollbar-color:var(--sb-thumb, rgba(165,190,255,.2)) transparent}
*::-webkit-scrollbar{width:5px;height:5px}
*::-webkit-scrollbar-track{background:transparent;margin:8px 0}
*::-webkit-scrollbar-thumb{background:var(--sb-thumb, rgba(165,190,255,.18));border-radius:999px;border:1px solid transparent;transition:background .2s}
*::-webkit-scrollbar-thumb:hover{background:var(--sb-thumb-hi, rgba(165,190,255,.38))}
*::-webkit-scrollbar-corner{background:transparent}
.sidebar::-webkit-scrollbar{width:3px}
html,body{height:100%;width:100%;background:var(--bg)}
:root:fullscreen,html:fullscreen{background:var(--bg)}
body{
  background:var(--bg);
  color:var(--surf-i, #eaf0ff);
  font-family:'Segoe UI Variable','Segoe UI',system-ui,-apple-system,BlinkMacSystemFont,sans-serif;
  -webkit-font-smoothing:antialiased;
  overflow:hidden;
  transition:background .32s var(--io), color .24s var(--io);
}
body::before{
  content:''; position:fixed; inset:0; pointer-events:none; z-index:0;
  background:
    radial-gradient(ellipse 65% 55% at 15% 10%, var(--bg-glow), transparent 72%),
    radial-gradient(ellipse 58% 52% at 86% 88%, var(--bg-glow2), transparent 70%);
}

/* GPU-Composited Pointer Spotlight (Zero Paint Cost on Move) */
#spotlight-veil{
  position:fixed; inset:0; pointer-events:none; z-index:44; opacity:0;
  background:radial-gradient(circle at center, rgba(10,16,32,0) 35%, rgba(3,6,14,.42) 100%);
  transition:opacity .28s var(--out);
}
#spotlight-bloom{
  position:fixed; top:0; left:0; width:640px; height:640px; margin:-320px 0 0 -320px;
  border-radius:50%; pointer-events:none; z-index:45; opacity:0; display:none;
  transform:translate3d(50vw, 30vh, 0);
  background:radial-gradient(circle, rgba(185,215,255,.17), rgba(110,165,255,.045) 48%, transparent 72%);
  transition:opacity .25s var(--out);
}
body.spotlight-on #spotlight-veil,
body.spotlight-on #spotlight-bloom{opacity:1}
body.spotlight-on #spotlight-bloom{display:block;will-change:transform,opacity}
body.theme-light #spotlight-veil{
  background:radial-gradient(circle at center, rgba(255,244,218,0) 40%, rgba(22,15,12,.34) 100%);
}
body.theme-light #spotlight-bloom{
  background:radial-gradient(circle, rgba(255,246,214,.42), rgba(255,226,170,.12) 48%, transparent 74%);
}

button,input,select,textarea{font:inherit;color:inherit}
button{border:0;background:none;cursor:pointer;touch-action:manipulation}
button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:2px solid var(--ind-acc);outline-offset:2px}
.mono{font-family:'Cascadia Mono','Consolas',ui-monospace,SFMono-Regular,monospace;font-variant-numeric:tabular-nums}
svg.i{width:17px;height:17px;flex:none;fill:currentColor;overflow:visible;transition:scale var(--t-pop) var(--spring-pop),rotate var(--t-pop) var(--spring-pop)}

/* ═════════════ Palette Slots ═════════════ */
.c-surface { --a:var(--surf-a); --b:var(--surf-b); --ink:var(--surf-i); --acc:var(--surf-acc); }
.c-indigo  { --a:var(--ind-a);  --b:var(--ind-b);  --ink:var(--ind-i);  --acc:var(--ind-acc); }
.c-cyan    { --a:var(--cya-a);  --b:var(--cya-b);  --ink:var(--cya-i);  --acc:var(--cya-acc); }
.c-amber   { --a:var(--amb-a);  --b:var(--amb-b);  --ink:var(--amb-i);  --acc:var(--amb-acc); }
.c-violet  { --a:var(--vio-a);  --b:var(--vio-b);  --ink:var(--vio-i);  --acc:var(--vio-acc); }
.c-emerald { --a:var(--eme-a);  --b:var(--eme-b);  --ink:var(--eme-i);  --acc:var(--eme-acc); }
.c-coral   { --a:var(--cor-a);  --b:var(--cor-b);  --ink:var(--cor-i);  --acc:var(--cor-acc); }

/* ═════════════ SEA GLASS MATERIAL (Fast Composited Dark + Light Adaptive) ═════════════ */
.glass{
  position:relative; isolation:isolate;
  --r:20px; --s:.35; --i:0;
  border-radius:var(--r);
  border:1px solid var(--rim-soft, rgba(255,255,255,.10));
  background:
    radial-gradient(ellipse 80% 70% at 24% 8%, rgba(255,255,255,var(--spec-base, .12)), rgba(255,255,255,0) 64%),
    linear-gradient(168deg, var(--a, #161e34) 0%, var(--b, #0c1121) 100%);
  color:var(--ink, #eaf0ff);
  box-shadow:
    0 8px 24px -6px var(--sh-mid, rgba(0,0,0,.48)),
    inset 0 1px 0 var(--rim-hi, rgba(255,255,255,.18));
  transition:
    background-color .28s var(--io),
    border-color .22s var(--io),
    transform var(--t-pop) var(--spring-pop),
    scale var(--t-pop) var(--spring-pop);
}
.glass > *{position:relative;z-index:2}

button.glass:hover{
  transform:translateY(-1.5px);
  border-color:color-mix(in srgb, var(--acc) 42%, var(--rim-hi, rgba(255,255,255,.25)));
  box-shadow:
    0 12px 28px -8px var(--sh-mid, rgba(0,0,0,.55)),
    0 0 16px -4px color-mix(in srgb, var(--acc) 35%, transparent),
    inset 0 1px 0 var(--rim-hi, rgba(255,255,255,.26));
}
button.glass:active{transform:translateY(1px) scale(.97);transition:transform .08s var(--out)}

.ripple-ring{
  position:absolute; border-radius:50%; pointer-events:none; z-index:1;
  background:radial-gradient(circle, rgba(255,255,255,.34) 0%, rgba(255,255,255,.06) 46%, transparent 72%);
  transform:translate(-50%,-50%) scale(0); opacity:.9;
  animation:causticRipple .48s var(--out) forwards;
}
@keyframes causticRipple{to{transform:translate(-50%,-50%) scale(2.4);opacity:0}}

@keyframes inflate{
  from{opacity:1;transform:translate3d(0,4px,0)}
  to{opacity:1;transform:translate3d(0,0,0)}
}
.boot-inflate{
  animation:inflate .18s var(--out) backwards;
}

/* ═════════════ App Shell: Full-Bleed Workspace ═════════════ */
.shell{
  position:relative; z-index:2; height:100vh; height:100dvh; width:100%;
  display:grid; grid-template-columns:228px minmax(0,1fr); gap:12px;
  padding:12px; max-width:none; margin:0;
  transition:grid-template-columns var(--t-soft) var(--spring-soft);
}
:fullscreen .shell, :-webkit-full-screen .shell{
  width:100vw; height:100vh; height:100dvh; max-width:none; padding:10px; gap:10px;
}
body.sb-collapsed .shell{grid-template-columns:68px minmax(0,1fr)}

/* ═════════════ Slim Collapsible Left Sidebar ═════════════ */
.sidebar{
  display:flex; flex-direction:column; gap:10px; padding:12px 10px; --r:24px; --s:.22; --i:0;
  overflow-y:auto; overflow-x:hidden; min-height:0;
}
.sb-brand{display:flex;align-items:center;padding:2px 4px}
.sb-logo{
  width:100%;display:flex;align-items:center;gap:10px;min-width:0;cursor:pointer;
  padding:5px 6px;border-radius:14px;transition:background .2s, scale var(--t-pop) var(--spring-pop);
}
.sb-logo:hover{background:var(--row-hover, rgba(255,255,255,.06))}
.sb-logo:active{scale:.96}
.brand-title{font-size:21px;font-weight:700;letter-spacing:-.03em;line-height:1.1}
.brand-title span{color:var(--ind-acc)}
.brand-title .wm-open{transition:opacity .2s}
.brand-meta{font-size:11px;opacity:.62;margin-top:3px;display:flex;align-items:center;gap:5px}
.status-dot{width:7px;height:7px;border-radius:50%;background:#34e89e;box-shadow:0 0 8px #34e89e;flex:none;transition:background .25s,box-shadow .25s}
.status-dot.offline{background:#fb7185;box-shadow:0 0 8px #fb7185}
.status-dot.warn{background:#fbbf24;box-shadow:0 0 8px #fbbf24}

body.sb-collapsed .sb-brand{justify-content:center;padding:2px 0}
body.sb-collapsed .sb-logo{width:44px;justify-content:center;padding:6px 0}
body.sb-collapsed .sb-brand-text{text-align:center!important}
body.sb-collapsed .brand-title .wm-open{display:none}
body.sb-collapsed .brand-title{font-size:18px;letter-spacing:-.02em}
body.sb-collapsed .brand-meta{justify-content:center}
body.sb-collapsed #connTxt,
body.sb-collapsed .sb-add-txt,
body.sb-collapsed .sb-add .kbd,
body.sb-collapsed .nav-txt,
body.sb-collapsed .nav-count,
body.sb-collapsed .nav-lbl,
body.sb-collapsed .ms-expanded,
body.sb-collapsed .sb-foot-txt{display:none}
body.sb-collapsed .sb-add{width:42px;height:42px;margin:0 auto;padding:0;--r:14px}
body.sb-collapsed .nav-group{align-items:center;gap:4px;padding-top:6px;border-top:1px solid var(--border-row, rgba(255,255,255,.07))}
body.sb-collapsed .nav-item{width:42px;height:38px;padding:0;justify-content:center;position:relative}
body.sb-collapsed .nav-left{gap:0;justify-content:center}
body.sb-collapsed .nav-dot-badge{display:block}
.nav-dot-badge{
  display:none;position:absolute;top:4px;right:4px;min-width:14px;height:14px;padding:0 3px;
  border-radius:999px;font-size:9px;font-weight:700;line-height:14px;text-align:center;
  background:var(--ind-acc);color:#060912;box-shadow:0 1px 4px rgba(0,0,0,.45);
}
.ms-compact{display:none;flex-direction:column;align-items:center;gap:2px;font-size:10.5px;font-weight:700;color:var(--cya-acc)}
body.sb-collapsed .mini-speed{padding:7px 2px;border-radius:13px}
body.sb-collapsed .ms-compact{display:flex}
body.sb-collapsed .sb-foot{flex-direction:column;align-items:center;gap:5px}
body.sb-collapsed .sb-foot-btn{width:42px;height:36px;flex:none;padding:0}

/* Primary Add CTA in Sidebar */
.sb-add{
  width:100%; height:44px; --r:16px; --s:.3; overflow:hidden; flex:none;
  display:flex; align-items:center; justify-content:center; gap:8px;
  font-size:14px; font-weight:700;
}
.kbd{
  font-size:10.5px; padding:2px 6px; border-radius:6px; opacity:.7;
  background:rgba(255,255,255,.14); font-weight:600;
}

/* Sidebar Navigation Groups */
.nav-group{display:flex;flex-direction:column;gap:3px}
.nav-lbl{
  font-size:10.5px; font-weight:700; letter-spacing:.11em; opacity:.48;
  padding:4px 10px 4px; text-transform:uppercase;
}
.nav-item{
  width:100%; height:34px; padding:0 11px; border-radius:12px;
  display:flex; align-items:center; justify-content:space-between; gap:8px;
  font-size:13.5px; font-weight:500; color:inherit; opacity:.78;
  transition:background .2s, opacity .2s, scale var(--t-pop) var(--spring-pop), translate var(--t-pop) var(--spring-pop);
}
.nav-item:hover{background:var(--row-hover, rgba(255,255,255,.07)); opacity:1}
.nav-item:active{scale:.97}
.nav-item.active{
  background:color-mix(in srgb, var(--ind-acc) 20%, transparent);
  opacity:1; font-weight:700;
  box-shadow:inset 0 0 0 1px color-mix(in srgb, var(--ind-acc) 36%, transparent);
}
.nav-left{display:flex;align-items:center;gap:9px;min-width:0}
.nav-count{
  font-size:11px; font-weight:700; min-width:22px; height:19px; padding:0 6px;
  border-radius:999px; display:grid; place-items:center;
  background:var(--pill-bg, rgba(255,255,255,.08)); opacity:.88;
}
.nav-item.active .nav-count{background:var(--ind-acc);color:#060912;opacity:1}

/* Compact Live Speed Widget pinned in Sidebar Footer */
.sb-spacer{flex:1}
.mini-speed{
  padding:11px 12px; border-radius:16px;
  background:var(--inset-bg, rgba(4,7,16,.48));
  border:1px solid var(--border-sub, rgba(255,255,255,.08));
  cursor:pointer; transition:border-color .2s, scale var(--t-pop) var(--spring-pop);
}
.mini-speed:hover{border-color:color-mix(in srgb, var(--cya-acc) 45%, transparent)}
.mini-speed:active{scale:.97}
.ms-top{display:flex;align-items:baseline;justify-content:space-between;gap:8px;margin-bottom:6px}
.ms-val{font-size:15.5px;font-weight:700;color:var(--cya-acc)}
.ms-sub{font-size:10.5px;opacity:.6}
.ms-spark{height:34px;width:100%;display:block;overflow:visible}

.sb-foot{display:flex;gap:6px;flex:none}
.sb-foot-btn{
  flex:1; height:36px; border-radius:12px; font-size:12.5px; font-weight:600;
  display:flex; align-items:center; justify-content:center; gap:6px;
  background:var(--pill-bg, rgba(255,255,255,.06)); opacity:.84;
  transition:background .2s, opacity .2s, scale var(--t-pop) var(--spring-pop);
}
.sb-foot-btn:hover{background:var(--row-hover, rgba(255,255,255,.12)); opacity:1}
.sb-foot-btn:active{scale:.95}
.sb-foot-btn.active{background:color-mix(in srgb, var(--ind-acc) 24%, transparent); color:var(--ind-acc); opacity:1}

/* ═════════════ Right Main Workspace ═════════════ */
.workspace{display:flex; flex-direction:column; gap:14px; min-width:0; min-height:0}

/* Auth / Connection Alert Banner */
.err-banner{
  display:none; padding:10px 16px; --r:18px; --s:-.2;
  align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap; flex:none;
}
.err-banner.show{display:flex; animation:viewIn .28s var(--out)}

/* Slim Focused Top Toolbar */
.top-toolbar{
  padding:12px 18px; --r:22px; --s:-.25; --i:1;
  display:flex; align-items:center; justify-content:space-between; gap:12px; flex-wrap:wrap;
  flex:none;
}
.tb-left{display:flex;align-items:center;gap:12px;min-width:0}
.mobile-menu-btn{display:none;width:36px;height:36px;border-radius:11px;place-items:center;background:var(--pill-bg, rgba(255,255,255,.08))}
.view-title{font-size:18px;font-weight:700;letter-spacing:-.01em}
.view-sub{font-size:12px;opacity:.62;margin-top:1px}

.tb-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.search-box{
  height:36px; padding:0 12px; border-radius:12px; width:220px;
  display:flex; align-items:center; gap:8px;
  background:var(--inset-bg, rgba(4,7,16,.52));
  border:1px solid var(--border-sub, rgba(255,255,255,.1));
  transition:border-color .2s, width .34s var(--spring-soft);
}
.search-box:focus-within{border-color:var(--ind-acc); width:260px}
.search-box input{flex:1;min-width:0;background:none;border:0;outline:0;font-size:13px}
.search-box input::placeholder{opacity:.48}

.tb-btn{
  height:36px; padding:0 12px; --r:12px; --s:.2; font-size:12.5px; font-weight:600;
  display:inline-flex; align-items:center; gap:6px; overflow:hidden;
}

/* Main Scrollable Content Surface */
.content-surface{
  flex:1; min-height:0; --r:26px; --s:.2; --i:2; overflow:hidden;
  display:flex; flex-direction:column;
}
.view{display:none; flex:1; min-height:0; overflow-y:auto}
.view.active{display:flex; flex-direction:column; animation:viewIn .32s var(--out)}
@keyframes viewIn{from{opacity:0;translate:0 7px}to{opacity:1;translate:0 0}}

/* Downloads Table — Clean, Breathable Hero */
.dl-scroll{flex:1; overflow:auto}
.dl-table{width:100%; border-collapse:collapse; min-width:680px}
.dl-table th{
  position:sticky; top:0; z-index:4; text-align:left;
  padding:12px 14px; font-size:11px; font-weight:700; letter-spacing:.09em;
  opacity:.72; background:var(--table-head, rgba(12,17,32,.96));
  border-bottom:1px solid var(--border-sub, rgba(255,255,255,.07));
}
.dl-table td.mono{white-space:nowrap}
.dl-table td{
  padding:12px 14px; border-bottom:1px solid var(--border-row, rgba(255,255,255,.05));
  vertical-align:middle; font-size:13.5px;
}
.dl-row{cursor:pointer; transition:background .18s}
.dl-row.entering{animation:rowIn .34s var(--spring-soft)}
@keyframes rowIn{from{opacity:0;translate:0 8px}to{opacity:1;translate:0 0}}
.dl-row:hover{background:var(--row-hover, rgba(255,255,255,.04))}
.dl-row.selected{background:color-mix(in srgb, var(--ind-acc) 14%, transparent)}

.file-cell{display:flex;align-items:center;gap:12px;max-width:350px}
.file-ico{
  width:38px;height:38px;border-radius:12px;flex:none;display:grid;place-items:center;
  background:var(--pill-bg, rgba(255,255,255,.07));
  border:1px solid var(--border-sub, rgba(255,255,255,.09)); color:var(--cya-acc);
}
.file-meta{min-width:0}
.file-name{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.file-sub{display:flex;align-items:center;gap:6px;margin-top:3px;font-size:11.5px;opacity:.68;flex-wrap:wrap}
.file-err{font-size:11px;color:var(--cor-acc);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:290px}
.origin-tag{
  display:inline-flex;align-items:center;padding:1px 7px;border-radius:999px;font-size:10.5px;font-weight:700;
}
.origin-tag.mcp{background:color-mix(in srgb, var(--vio-acc) 22%, transparent);color:var(--vio-acc)}
.origin-tag.human{background:color-mix(in srgb, var(--cya-acc) 18%, transparent);color:var(--cya-acc)}
.origin-tag.sys{background:color-mix(in srgb, var(--ind-acc) 18%, transparent);color:var(--ind-acc)}
.cat-tag{
  font-size:10.5px;padding:1px 6px;border-radius:6px;
  background:var(--pill-bg, rgba(255,255,255,.08));border:1px solid var(--border-sub, rgba(255,255,255,.08));
}

.status-pill{
  display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;
  font-size:11.5px;font-weight:700;text-transform:capitalize;
}
.st-active    {background:color-mix(in srgb, var(--cya-acc) 18%, transparent); color:var(--cya-acc)}
.st-queued    {background:color-mix(in srgb, var(--amb-acc) 18%, transparent); color:var(--amb-acc)}
.st-paused    {background:color-mix(in srgb, var(--vio-acc) 18%, transparent); color:var(--vio-acc)}
.st-completed {background:color-mix(in srgb, var(--eme-acc) 18%, transparent); color:var(--eme-acc)}
.st-failed    {background:color-mix(in srgb, var(--cor-acc) 18%, transparent); color:var(--cor-acc)}
.st-canceled  {background:var(--pill-bg, rgba(255,255,255,.09)); opacity:.72}

.prog-cell{width:190px}
.prog-top{display:flex;justify-content:space-between;font-size:11.5px;margin-bottom:5px;opacity:.78}
.prog-track{height:14px;display:flex;align-items:center}
.prog-track svg{width:100%;height:14px;display:block;overflow:visible}

.row-acts{display:flex;align-items:center;gap:4px}
.ico-btn{
  width:30px;height:30px;border-radius:10px;display:grid;place-items:center;
  background:var(--pill-bg, rgba(255,255,255,.05)); opacity:.8;
  transition:background .18s, opacity .18s, scale var(--t-pop) var(--spring-pop);
}
.ico-btn:hover{background:var(--row-hover, rgba(255,255,255,.14)); opacity:1; scale:1.1}
.ico-btn:active{scale:.88}
.ico-btn.danger:hover{background:rgba(244,63,94,.24); color:#fb7185}

.empty-state{
  margin:auto; padding:48px 20px; text-align:center; opacity:.65;
  display:flex; flex-direction:column; align-items:center; gap:12px;
}

/* Secondary Views (Queues, Schedules, Events, Settings) */
.pad-view{padding:22px 24px; display:flex; flex-direction:column; gap:20px}
.sec-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.sec-head h3{font-size:15.5px;font-weight:700}
.sec-desc{font-size:12.5px;opacity:.6;margin-top:2px}
.card-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:14px}
.sub-card{
  padding:16px 18px; border-radius:18px;
  background:var(--inset-bg, rgba(5,8,18,.42));
  border:1px solid var(--border-sub, rgba(255,255,255,.08));
  transition:border-color .22s, translate var(--t-pop) var(--spring-pop), background .22s;
}
.sub-card:hover{border-color:color-mix(in srgb, var(--ind-acc) 36%, transparent); translate:0 -1.5px}
.sub-top{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px}
.sub-title{font-weight:700;font-size:14.5px}
.sub-meta{font-size:12px;opacity:.72;display:flex;flex-wrap:wrap;gap:10px;margin-top:10px}
.sub-acts{display:flex;gap:6px;flex-wrap:wrap;margin-top:12px;padding-top:10px;border-top:1px solid var(--border-row, rgba(255,255,255,.06))}

/* Toggle Switch */
.switch{
  width:42px;height:24px;border-radius:12px;padding:3px;position:relative;
  background:var(--pill-bg, rgba(255,255,255,.15)); transition:background .28s; flex:none;
}
.switch.on{background:var(--eme-acc)}
.switch::after{
  content:'';display:block;width:18px;height:18px;border-radius:50%;background:#fff;
  box-shadow:0 2px 5px rgba(0,0,0,.35); transition:translate var(--t-pop) var(--spring-pop);
}
.switch.on::after{translate:18px 0}

/* Events List */
.seg-filter{display:inline-flex;gap:4px;padding:3px;border-radius:12px;background:var(--inset-bg, rgba(4,7,16,.48));border:1px solid var(--border-sub, rgba(255,255,255,.08))}
.seg-fbtn{padding:5px 11px;border-radius:9px;font-size:12px;font-weight:600;opacity:.7;transition:background .2s, opacity .2s}
.seg-fbtn.active{background:var(--ind-acc);color:#060912;opacity:1}
.event-list{display:flex;flex-direction:column;gap:8px}
.event-row{
  display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;
  padding:11px 14px;border-radius:14px;
  background:var(--inset-bg, rgba(5,8,18,.42));
  border:1px solid var(--border-sub, rgba(255,255,255,.07)); font-size:13px;
}

/* ═════════════ Dedicated Settings View ═════════════ */
.settings-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px}
.set-box{
  padding:18px 20px; border-radius:20px;
  background:var(--inset-bg, rgba(5,8,18,.42));
  border:1px solid var(--border-sub, rgba(255,255,255,.08));
  display:flex; flex-direction:column; gap:14px;
}
.set-box h4{font-size:14px;font-weight:700;letter-spacing:.02em;display:flex;align-items:center;gap:8px}
.set-row{
  display:flex;align-items:center;justify-content:space-between;gap:12px;
  padding-top:10px;border-top:1px solid var(--border-row, rgba(255,255,255,.06));
}
.set-row:first-of-type{padding-top:0;border-top:0}
.set-row-lbl{font-size:13.5px;font-weight:600}
.set-row-sub{font-size:11.5px;opacity:.58;margin-top:2px}

.theme-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.theme-swatch{
  padding:11px 10px; border-radius:14px; text-align:left;
  border:1.5px solid var(--border-sub, rgba(255,255,255,.1));
  background:var(--pill-bg, rgba(255,255,255,.04));
  transition:scale var(--t-pop) var(--spring-pop), border-color .2s;
}
.theme-swatch:hover{scale:1.03}
.theme-swatch:active{scale:.96}
.theme-swatch.sel{border-color:var(--ind-acc); box-shadow:0 0 0 2px color-mix(in srgb, var(--ind-acc) 28%, transparent)}
.swatch-dots{display:flex;gap:4px;margin-bottom:7px}
.swatch-dots i{width:14px;height:14px;border-radius:50%;display:block;border:1px solid rgba(255,255,255,.22)}
.swatch-name{font-size:12px;font-weight:700}

.stepper-inline{display:inline-flex;align-items:center;gap:8px}
.step-btn{
  width:28px;height:28px;border-radius:9px;display:grid;place-items:center;
  background:var(--pill-bg, rgba(255,255,255,.09)); font-weight:700;
  transition:scale var(--t-pop) var(--spring-pop), background .2s;
}
.step-btn:hover{background:var(--row-hover, rgba(255,255,255,.18)); scale:1.08}
.step-btn:active{scale:.9}

.field{display:flex;flex-direction:column;gap:5px}
.field label{font-size:11px;font-weight:700;letter-spacing:.08em;opacity:.62;text-transform:uppercase}
.field input,.field select,.field textarea{
  padding:9px 12px;border-radius:12px;font-size:13px;
  background:var(--input-bg, rgba(3,6,14,.62));
  border:1px solid var(--border-sub, rgba(255,255,255,.11)); outline:0;
}
.field input:focus,.field select:focus,.field textarea:focus{border-color:var(--ind-acc)}
.field select option{background:#101628;color:#eaf0ff}
body.theme-light .field select option{background:#f5f6f3;color:#1f2740}

.code-box{
  padding:11px 13px;border-radius:13px;background:rgba(3,6,14,.78);color:#bfe6ff;
  border:1px solid rgba(255,255,255,.1);font-size:11.5px;line-height:1.5;overflow-x:auto;white-space:pre;
}

.adv-toggle{
  display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;
  color:var(--cya-acc);padding:4px 0;margin-bottom:10px;opacity:.9;
}
.adv-toggle:hover{opacity:1}
.adv-pane{display:none;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-bottom:14px;padding-top:10px;border-top:1px dashed var(--border-sub, rgba(255,255,255,.12))}
.adv-pane.open{display:grid;animation:viewIn .25s var(--out)}

.day-pills{display:flex;gap:5px;flex-wrap:wrap}
.day-pill{
  padding:4px 9px;border-radius:9px;font-size:11.5px;font-weight:600;
  background:var(--pill-bg, rgba(255,255,255,.07));opacity:.7;transition:background .2s,opacity .2s,scale var(--t-pop) var(--spring-pop);
}
.day-pill.on{background:var(--ind-acc);color:#060912;opacity:1}
.day-pill:active{scale:.92}

.domain-list{display:flex;flex-direction:column;gap:7px}
.domain-row{
  display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 11px;border-radius:11px;
  background:var(--pill-bg, rgba(255,255,255,.04));border:1px solid var(--border-row, rgba(255,255,255,.07));font-size:12.5px;
}

/* ═════════════ Modals & Slide-Over Inspector ═════════════ */
.modal-wrap{
  position:fixed;inset:0;z-index:70;display:grid;place-items:center;padding:16px;
  background:rgba(2,4,10,.72);
  opacity:0;pointer-events:none;transition:opacity .22s;
}
.modal-wrap.open{opacity:1;pointer-events:auto}
.modal{
  width:min(580px,100%);max-height:92vh;overflow-y:auto;padding:22px 24px;--r:26px;--s:.25;
  transform:scale(.94) translate3d(0,12px,0);
  transition:transform var(--t-pop) var(--spring-pop);
}
.modal-wrap.open .modal{transform:scale(1) translate3d(0,0,0)}
.seg-tabs{
  display:inline-flex;padding:3px;border-radius:12px;gap:3px;margin-bottom:14px;
  background:var(--inset-bg, rgba(4,7,16,.55)); border:1px solid var(--border-sub, rgba(255,255,255,.08));
}
.seg-tab{
  padding:6px 14px;border-radius:9px;font-size:12.5px;font-weight:600;opacity:.68;transition:background .2s, opacity .2s;
}
.seg-tab.active{background:var(--ind-acc);color:#060912;opacity:1}

.drawer-backdrop{
  position:fixed;inset:0;background:rgba(2,4,10,.64);
  z-index:60;opacity:0;pointer-events:none;transition:opacity .22s;
}
.drawer-backdrop.open{opacity:1;pointer-events:auto}
.drawer{
  position:fixed;top:16px;right:16px;bottom:16px;width:min(440px,calc(100vw - 32px));
  z-index:61;padding:22px;--r:26px;--s:.25;overflow-y:auto;
  transform:translate3d(calc(100% + 36px),0,0); transition:transform var(--t-snap) var(--spring-snap);
}
.drawer.open{transform:translate3d(0,0,0)}
.chunk-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(32px,1fr));gap:6px;margin:10px 0 14px}
.chunk{height:24px;border-radius:7px;background:var(--pill-bg, rgba(255,255,255,.07));overflow:hidden;position:relative}
.chunk > i{position:absolute;inset:0;width:var(--w,0%);background:linear-gradient(90deg,var(--ind-acc),var(--cya-acc));transition:width .35s linear}
.kv-list{display:flex;flex-direction:column;gap:9px;margin-top:12px}
.kv{display:flex;justify-content:space-between;gap:12px;font-size:12.5px;padding-bottom:8px;border-bottom:1px solid var(--border-row, rgba(255,255,255,.06))}
.kv span:first-child{opacity:.58;flex:none}
.kv span:last-child{text-align:right;word-break:break-all;font-weight:500}
.dr-panel{
  margin-top:14px;padding:12px 14px;border-radius:16px;
  background:var(--inset-bg, rgba(4,7,16,.44));border:1px solid var(--border-sub, rgba(255,255,255,.08));
}

/* Toast */
.toast{
  position:fixed;left:50%;bottom:22px;z-index:85;height:44px;padding:0 16px 0 18px;
  --r:22px;--s:.3;display:flex;align-items:center;gap:14px;font-size:13.5px;font-weight:600;
  opacity:0;pointer-events:none;transform:translate3d(-50%,24px,0) scale(.86);
  transition:transform .22s var(--in),opacity .18s;
}
.toast.show{
  opacity:1;pointer-events:auto;transform:translate3d(-50%,0,0) scale(1);
  transition:transform var(--t-pop) var(--spring-pop),opacity .15s;
}
.toast button{color:var(--cya-acc);font-weight:700;padding:4px 8px;border-radius:8px}

/* Responsive Mobile Drawer Sidebar & Adaptive Columns */
.mobile-scrim{display:none;position:fixed;inset:0;background:rgba(2,4,10,.56);z-index:64}
.mobile-sb-close{display:none}
@media (max-width:1360px){
  .top-toolbar{padding:11px 14px;gap:10px}
  .tb-right{gap:6px}
  .search-box{width:175px}
  .search-box:focus-within{width:205px}
  .tb-btn{padding:0 10px;font-size:12px}
}
@media (max-width:920px){
  .shell{grid-template-columns:1fr;padding:10px;gap:10px}
  .sidebar{
    position:fixed;left:12px;top:12px;bottom:12px;width:276px;z-index:65;
    transform:translate3d(calc(-100% - 36px),0,0); transition:transform var(--t-snap) var(--spring-snap);
  }
  .sidebar.boot-inflate{animation:none!important}
  .sidebar.mobile-open{transform:translate3d(0,0,0)}
  .mobile-scrim.open{display:block}
  .mobile-sb-close{display:grid;flex:none}
  .mobile-menu-btn{display:grid}
  .search-box{width:165px}
  .search-box:focus-within{width:195px}
  .dl-table{min-width:560px}
}
@media (max-width:640px){
  .shell{padding:8px;gap:8px}
  .top-toolbar{padding:10px 12px;gap:8px}
  .tb-right{width:100%;justify-content:flex-start;gap:5px}
  .search-box,.search-box:focus-within{width:100%;flex:1 1 100%}
  .tb-btn{height:32px;padding:0 9px;font-size:11.5px}
  .dl-table{min-width:0;width:100%;table-layout:fixed}
  .dl-table th,.dl-table td{padding:8px 5px;font-size:11.5px}
  .dl-table th:nth-child(2),.dl-table td:nth-child(2){width:82px}
  .dl-table th:nth-child(3),.dl-table td:nth-child(3){width:76px}
  .dl-table th:nth-child(4),.dl-table td:nth-child(4),
  .dl-table th:nth-child(5),.dl-table td:nth-child(5),
  .dl-table th:nth-child(6),.dl-table td:nth-child(6){display:none}
  .dl-table th:nth-child(7),.dl-table td:nth-child(7){width:84px}
  .file-cell{max-width:none;gap:7px}
  .file-ico{width:26px;height:26px;border-radius:8px}
  .prog-cell{width:auto}
  .status-pill{padding:3px 7px;font-size:10.5px}
  .row-acts{gap:2px;flex-wrap:wrap}
  .ico-btn{width:24px;height:24px;border-radius:7px}
}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{transition-duration:.01s!important;transition-delay:0s!important;animation:none!important}
}
</style>
</head>
<body>

<svg width="0" height="0" style="position:absolute" aria-hidden="true">
  <symbol id="i-add" viewBox="0 0 24 24"><path d="M11 19v-6H5v-2h6V5h2v6h6v2h-6v6h-2z"/></symbol>
  <symbol id="i-menu" viewBox="0 0 24 24"><path d="M3 18v-2h18v2H3zm0-5v-2h18v2H3zm0-5V6h18v2H3z"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><path d="M19.6 21l-6.3-6.3q-.75.6-1.725.95T9.5 16q-2.725 0-4.612-1.888T3 9.5q0-2.725 1.888-4.612T9.5 3q2.725 0 4.612 1.888T16 9.5q0 1.1-.35 2.075T14.7 13.3l6.3 6.3-1.4 1.4zM9.5 14q1.875 0 3.188-1.313T14 9.5q0-1.875-1.313-3.188T9.5 5q-1.875 0-3.188 1.313T5 9.5q0 1.875 1.313 3.188T9.5 14z"/></symbol>
  <symbol id="i-play" viewBox="0 0 24 24"><path d="M8 19V5l11 7-11 7z"/></symbol>
  <symbol id="i-pause" viewBox="0 0 24 24"><path d="M14 19V5h4v14h-4zm-8 0V5h4v14H6z"/></symbol>
  <symbol id="i-stop" viewBox="0 0 24 24"><path d="M6 6h12v12H6z"/></symbol>
  <symbol id="i-trash" viewBox="0 0 24 24"><path d="M7 21q-.825 0-1.413-.588T5 19V6H4V4h5V3h6v1h5v2h-1v13q0 .825-.588 1.413T17 21H7zm2-4h2V8H9v9zm4 0h2V8h-2v9z"/></symbol>
  <symbol id="i-retry" viewBox="0 0 24 24"><path d="M12 20q-3.35 0-5.675-2.325T4 12q0-3.35 2.325-5.675T12 4q1.725 0 3.3.712T18 6.75V4h2v7h-7V9h4.2q-.8-1.4-2.187-2.2T12 6Q9.5 6 7.75 7.75T6 12q0 2.5 1.75 4.25T12 18q1.925 0 3.475-1.1T17.65 14h2.1q-.7 2.65-2.85 4.325T12 20z"/></symbol>
  <symbol id="i-settings" viewBox="0 0 24 24"><path d="M10.825 22q-.675 0-1.162-.45t-.588-1.125l-.3-2.15q-.325-.125-.775-.375t-.725-.475l-1.95.825q-.625.275-1.25.038t-.95-.813L2.05 15.6q-.325-.575-.188-1.225t.663-1.075l1.675-1.25q-.05-.25-.075-.525T4.1 11q0-.25.025-.525t.075-.525L2.525 8.7q-.525-.4-.663-1.05t.188-1.225L3.125 4.55q.325-.575.95-.813t1.25.038l1.95.825q.325-.225.725-.475t.775-.375l.3-2.15q.1-.675.588-1.137T10.825 0h2.35q.675 0 1.163.463t.587 1.137l.3 2.15q.325.125.775.375t.725.475l1.95-.825q.625-.275 1.25-.038t.95.813l1.075 1.875q.325.575.188 1.225t-.663 1.075l-1.675 1.25q.05.25.075.525t.025.525q0 .25-.025.525t-.075.525l1.675 1.25q.525.4.663 1.05t-.188 1.225l-1.075 1.875q-.325.575-.95.813t-1.25-.038l-1.95-.825q-.325.225-.725.475t-.775.375l-.3 2.15q-.1.675-.587 1.125T13.175 22h-2.35zM12 14.5q1.45 0 2.475-1.025T15.5 11q0-1.45-1.025-2.475T12 7.5q-1.45 0-2.475 1.025T8.5 11q0 1.45 1.025 2.475T12 14.5z"/></symbol>
  <symbol id="i-info" viewBox="0 0 24 24"><path d="M11 17h2v-6h-2v6zm1-8q.425 0 .713-.288T13 8q0-.425-.288-.713T12 7q-.425 0-.713.288T11 8q0 .425.288.713T12 9zm0 13q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22z"/></symbol>
  <symbol id="i-close" viewBox="0 0 24 24"><path d="M6.4 19L5 17.6l5.6-5.6L5 6.4 6.4 5l5.6 5.6L17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4-5.6-5.6L6.4 19z"/></symbol>
  <symbol id="i-file" viewBox="0 0 24 24"><path d="M6 22q-.825 0-1.413-.588T4 20V4q0-.825.588-1.413T6 2h8l6 6v12q0 .825-.588 1.413T18 22H6zm7-13h5l-5-5v5z"/></symbol>
  <symbol id="i-video" viewBox="0 0 24 24"><path d="M4 20q-.825 0-1.413-.588T2 18V6q0-.825.588-1.413T4 4h12q.825 0 1.413.588T18 6v4.5l4-4v11l-4-4V18q0 .825-.588 1.413T16 20H4z"/></symbol>
  <symbol id="i-music" viewBox="0 0 24 24"><path d="M10 21q-1.65 0-2.825-1.175T6 17q0-1.65 1.175-2.825T10 13q.575 0 1.063.138t.937.412V3h6v4h-4v10q0 1.65-1.175 2.825T10 21z"/></symbol>
  <symbol id="i-archive" viewBox="0 0 24 24"><path d="M5 21q-.825 0-1.413-.588T3 19V6.5q0-.375.125-.7t.35-.6L4.9 3.45q.275-.35.675-.55T6.45 2.7h11.1q.475 0 .875.2t.675.55l1.425 1.75q.225.275.35.6t.125.7V19q0 .825-.588 1.413T19 21H5zm.4-15h13.2l-.85-1H6.25L5.4 6zM5 8v11h14V8H5zm4 5h6v-2H9v2z"/></symbol>
  <symbol id="i-image" viewBox="0 0 24 24"><path d="M5 21q-.825 0-1.413-.588T3 19V5q0-.825.588-1.413T5 3h14q.825 0 1.413.588T21 5v14q0 .825-.588 1.413T19 21H5zm1-4h12l-3.75-5-3 4L9 13l-3 4z"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><path d="M9 18q-.825 0-1.413-.588T7 16V4q0-.825.588-1.413T9 2h9q.825 0 1.413.588T20 4v12q0 .825-.588 1.413T18 18H9zm-4 4q-.825 0-1.413-.588T3 20V6h2v14h11v2H5z"/></symbol>
  <symbol id="i-queue" viewBox="0 0 24 24"><path d="M3 16v-2h10v2H3zm0-4v-2h14v2H3zm0-4V6h14v2H3zm14 12v-4h-4v-2h4v-4h2v4h4v2h-4v4h-2z"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24"><path d="M12 22q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22zm3.3-5.3l1.4-1.4-3.7-3.7V7h-2v5.4l4.3 4.3z"/></symbol>
  <symbol id="i-bot" viewBox="0 0 24 24"><path d="M12 2a2 2 0 0 1 2 2c0 .74-.4 1.39-1 1.73V7h1a7 7 0 0 1 7 7h1a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1h-1v1a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-1H2a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1h1a7 7 0 0 1 7-7h1V5.73c-.6-.34-1-.99-1-1.73a2 2 0 0 1 2-2zM7.5 13a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zm9 0a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z"/></symbol>
  <symbol id="i-palette" viewBox="0 0 24 24"><path d="M12 22q-2.05 0-3.875-.788t-3.187-2.15q-1.363-1.362-2.15-3.187T2 12q0-2.075.813-3.9t2.2-3.175q1.387-1.35 3.237-2.138T12.2 2q2 0 3.775.688t3.113 1.9q1.337 1.212 2.125 2.875T22 11.05q0 2.875-1.75 4.413T16 17h-1.85q-.225 0-.312.125t-.088.275q0 .3.375.863t.375 1.287q0 1.25-.688 1.85T12 22z"/></symbol>
  <symbol id="i-inbox" viewBox="0 0 24 24"><path d="M5 21q-.825 0-1.413-.588T3 19V5q0-.825.588-1.413T5 3h14q.825 0 1.413.588T21 5v14q0 .825-.588 1.413T19 21H5zm0-2h14v-3h-3q-.75.95-1.788 1.475T12 18q-1.175 0-2.212-.525T8 16H5v3zm7-3q.95 0 1.725-.55T14.8 14H19V5H5v9h4.2q.3.9 1.075 1.45T12 16z"/></symbol>
  <symbol id="i-active" viewBox="0 0 24 24"><path d="M12 16l-5-5 1.4-1.45 2.6 2.6V4h2v8.15l2.6-2.6L17 11l-5 5zm-6 4q-.825 0-1.413-.588T4 18v-3h2v3h12v-3h2v3q0 .825-.588 1.413T18 20H6z"/></symbol>
  <symbol id="i-hourglass" viewBox="0 0 24 24"><path d="M6 22v-6l4-4-4-4V2h12v6l-4 4 4 4v6H6zm2-2h8v-3.15l-4-4-4 4V20zm4-9.85l4-4V4H8v2.15l4 4z"/></symbol>
  <symbol id="i-pause-circle" viewBox="0 0 24 24"><path d="M9 16h2V8H9v8zm4 0h2V8h-2v8zm-1 6q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22z"/></symbol>
  <symbol id="i-check-circle" viewBox="0 0 24 24"><path d="M10.6 16.6l7.05-7.05-1.4-1.4-5.65 5.65-2.85-2.85-1.4 1.4 4.25 4.25zM12 22q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22z"/></symbol>
  <symbol id="i-error-circle" viewBox="0 0 24 24"><path d="M12 17q.425 0 .713-.288T13 16q0-.425-.288-.713T12 15q-.425 0-.713.288T11 16q0 .425.288.713T12 17zm-1-4h2V7h-2v6zm1 9q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22z"/></symbol>
  <symbol id="i-cancel-circle" viewBox="0 0 24 24"><path d="m8.4 17 3.6-3.6 3.6 3.6 1.4-1.4-3.6-3.6L17 8.4 15.6 7 12 10.6 8.4 7 7 8.4l3.6 3.6L7 15.6 8.4 17zm3.6 5q-2.075 0-3.9-.788t-3.175-2.137q-1.35-1.35-2.137-3.175T2 12q0-2.075.788-3.9t2.137-3.175q1.35-1.35 3.175-2.137T12 2q2.075 0 3.9.788t3.175 2.137q1.35 1.35 2.138 3.175T22 12q0 2.075-.788 3.9t-2.137 3.175q-1.35 1.35-3.175 2.138T12 22z"/></symbol>
  <symbol id="i-shield" viewBox="0 0 24 24"><path d="M12 22q-3.475-.875-5.738-3.988T4 11.1V5l8-3 8 3v6.1q0 3.8-2.263 6.913T12 22zm-1.05-6.6 5.65-5.65-1.4-1.4-4.25 4.25-2.1-2.1-1.4 1.4 3.5 3.5z"/></symbol>
  <symbol id="i-key" viewBox="0 0 24 24"><path d="M7 14q-1.65 0-2.825-1.175T3 10q0-1.65 1.175-2.825T7 6q1.3 0 2.313.738T10.75 8.6L11 9h10v4h-2v2h-3v-2h-5l-.25.4q-.425 1.125-1.438 1.863T7 14zm0-2q.825 0 1.413-.588T9 10q0-.825-.588-1.413T7 8q-.825 0-1.413.588T5 10q0 .825.588 1.413T7 12z"/></symbol>
  <symbol id="i-sweep" viewBox="0 0 24 24"><path d="M15 16h4v2h-4v-2zm0-8h7v2h-7V8zm0 4h6v2h-6v-2zM3 18c0 1.1.9 2 2 2h6c1.1 0 2-.9 2-2V8H3v10zM14 5h-3l-1-1H6L5 5H2v2h12V5z"/></symbol>
  <symbol id="i-fullscreen" viewBox="0 0 24 24"><path d="M5 19v-5h2v3h3v2H5zm10 0v-2h3v-3h2v5h-5zM5 10V5h5v2H7v3H5zm13 0V7h-3V5h5v5h-2z"/></symbol>
  <symbol id="i-fullscreen-exit" viewBox="0 0 24 24"><path d="M8 19v-3H5v-2h5v5H8zm6 0v-5h5v2h-3v3h-2zM5 10V8h3V5h2v5H5zm9 0V5h2v3h3v2h-5z"/></symbol>
</svg>

<div id="spotlight-veil" aria-hidden="true"></div>
<div id="spotlight-bloom" aria-hidden="true"></div>

<div class="shell">
  <div class="mobile-scrim" id="mobileScrim"></div>
  <!-- ═════════════ Slim Collapsible Left Sidebar ═════════════ -->
  <aside class="glass c-surface sidebar boot-inflate" id="sidebar">
    <div class="sb-brand" style="justify-content:space-between;gap:6px">
      <button class="sb-logo" id="brandLogoBtn" title="Click OpenDL to collapse or expand sidebar ([)" aria-label="Toggle sidebar">
        <div class="sb-brand-text" style="text-align:left;padding:2px 4px">
          <div class="brand-title"><span class="wm-open">Open</span><span>DL</span></div>
          <div class="brand-meta"><span class="status-dot warn" id="connDot"></span><span id="connTxt">Connecting…</span></div>
        </div>
      </button>
      <button class="ico-btn mobile-sb-close" id="mobileSbCloseBtn" type="button" aria-label="Close sidebar"><svg class="i"><use href="#i-close"/></svg></button>
    </div>

    <button class="glass c-indigo sb-add" id="openAddBtn" title="New Download (N)">
      <svg class="i"><use href="#i-add"/></svg>
      <span class="sb-add-txt">New Download</span>
      <span class="kbd mono">N</span>
    </button>

    <div class="nav-group">
      <div class="nav-lbl">Transfers</div>
      <button class="nav-item active" data-nav="downloads" data-filter="all" title="All Downloads">
        <span class="nav-left"><svg class="i" style="color:var(--ind-acc)"><use href="#i-inbox"/></svg><span class="nav-txt">All Downloads</span></span>
        <span class="nav-count mono" id="cAll">0</span>
        <span class="nav-dot-badge mono" id="bAll">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="active" title="Active">
        <span class="nav-left"><svg class="i" style="color:var(--cya-acc)"><use href="#i-active"/></svg><span class="nav-txt">Active</span></span>
        <span class="nav-count mono" id="cActive">0</span>
        <span class="nav-dot-badge mono" id="bAct" style="background:var(--cya-acc)">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="queued" title="Queued">
        <span class="nav-left"><svg class="i" style="color:var(--amb-acc)"><use href="#i-hourglass"/></svg><span class="nav-txt">Queued</span></span>
        <span class="nav-count mono" id="cQueued">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="paused" title="Paused">
        <span class="nav-left"><svg class="i" style="color:var(--vio-acc)"><use href="#i-pause-circle"/></svg><span class="nav-txt">Paused</span></span>
        <span class="nav-count mono" id="cPaused">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="completed" title="Completed">
        <span class="nav-left"><svg class="i" style="color:var(--eme-acc)"><use href="#i-check-circle"/></svg><span class="nav-txt">Completed</span></span>
        <span class="nav-count mono" id="cDone">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="failed" title="Failed">
        <span class="nav-left"><svg class="i" style="color:var(--cor-acc)"><use href="#i-error-circle"/></svg><span class="nav-txt">Failed</span></span>
        <span class="nav-count mono" id="cFailed">0</span>
      </button>
      <button class="nav-item" data-nav="downloads" data-filter="canceled" title="Canceled">
        <span class="nav-left"><svg class="i" style="opacity:.65"><use href="#i-cancel-circle"/></svg><span class="nav-txt">Canceled</span></span>
        <span class="nav-count mono" id="cCanceled">0</span>
      </button>
    </div>

    <div class="nav-group">
      <div class="nav-lbl">Automation</div>
      <button class="nav-item" data-nav="queues" title="Queues">
        <span class="nav-left"><svg class="i"><use href="#i-queue"/></svg><span class="nav-txt">Queues</span></span>
        <span class="nav-count mono" id="cQueues">0</span>
      </button>
      <button class="nav-item" data-nav="schedules" title="Schedules">
        <span class="nav-left"><svg class="i"><use href="#i-clock"/></svg><span class="nav-txt">Schedules</span></span>
        <span class="nav-count mono" id="cSched">0</span>
      </button>
      <button class="nav-item" data-nav="events" title="MCP & Events">
        <span class="nav-left"><svg class="i"><use href="#i-bot"/></svg><span class="nav-txt">MCP & Events</span></span>
        <span class="nav-count mono" id="cEvents">0</span>
      </button>
    </div>

    <div class="sb-spacer"></div>

    <!-- Compact Live Speed Widget -->
    <div class="mini-speed" id="miniSpeedCard" title="Live Speed · Click to toggle Eco Cap (12 MB/s)">
      <div class="ms-expanded">
        <div class="ms-top">
          <span class="ms-val mono" id="liveSpeed">0 B/s</span>
          <span class="ms-sub mono" id="capBadge">Unlimited</span>
        </div>
        <svg class="ms-spark" viewBox="0 0 220 34" preserveAspectRatio="none">
          <defs>
            <linearGradient id="sparkGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="var(--cya-acc)" stop-opacity="0.45"/>
              <stop offset="100%" stop-color="var(--cya-acc)" stop-opacity="0.0"/>
            </linearGradient>
          </defs>
          <path id="sparkArea" fill="url(#sparkGrad)"/>
          <path id="sparkLine" fill="none" stroke="var(--cya-acc)" stroke-width="2" stroke-linecap="round"/>
        </svg>
        <div style="display:flex;justify-content:space-between;font-size:10.5px;opacity:.58;margin-top:4px" class="mono">
          <span id="peakLbl">Peak 0 B/s</span>
          <span id="sessLbl">0 B</span>
        </div>
      </div>
      <div class="ms-compact mono">
        <span class="status-dot" style="width:6px;height:6px"></span>
        <span id="compactSpd">0</span>
      </div>
    </div>

    <div class="sb-foot">
      <button class="sb-foot-btn" id="quickThemeBtn" title="Cycle Sea Glass theme (G)">
        <svg class="i" style="width:15px;height:15px"><use href="#i-palette"/></svg>
        <span class="sb-foot-txt" id="themeShort">Abyssal</span>
      </button>
      <button class="sb-foot-btn" data-nav="settings" id="navSettingsBtn" title="Settings & MCP (S)">
        <svg class="i" style="width:15px;height:15px"><use href="#i-settings"/></svg>
        <span class="sb-foot-txt">Settings</span>
      </button>
    </div>
  </aside>

  <!-- ═════════════ Main Focused Workspace ═════════════ -->
  <div class="workspace">
    <!-- Auth / Daemon Error Banner -->
    <div class="glass c-coral err-banner" id="errBanner">
      <div style="display:flex;align-items:center;gap:10px;min-width:0">
        <svg class="i"><use href="#i-error-circle"/></svg>
        <span id="errText" style="font-size:13px;font-weight:600">Cannot reach OpenDL daemon</span>
      </div>
      <div style="display:flex;gap:8px">
        <button class="glass c-surface tb-btn" id="openAuthBtn" style="height:30px;padding:0 11px"><svg class="i" style="width:14px;height:14px"><use href="#i-key"/></svg>Enter Token</button>
        <button class="glass c-surface tb-btn" id="retryConnBtn" style="height:30px;padding:0 11px"><svg class="i" style="width:14px;height:14px"><use href="#i-retry"/></svg>Retry</button>
      </div>
    </div>

    <!-- Slim Top Header -->
    <header class="glass c-surface top-toolbar boot-inflate">
      <div class="tb-left">
        <button class="mobile-menu-btn" id="mobileMenuBtn" aria-label="Toggle menu"><svg class="i"><use href="#i-menu"/></svg></button>
        <div>
          <div class="view-title" id="viewTitle">All Downloads</div>
          <div class="view-sub" id="viewSub">Connecting to daemon…</div>
        </div>
      </div>

      <div class="tb-right">
        <div class="search-box" id="searchBox">
          <svg class="i" style="width:15px;height:15px;opacity:.55"><use href="#i-search"/></svg>
          <input id="filterInput" type="search" placeholder="Search downloads…">
          <span class="kbd mono" style="opacity:.45">/</span>
        </div>
        <button class="glass c-surface tb-btn" id="pauseAllBtn" title="Pause all active & queued"><svg class="i"><use href="#i-pause"/></svg><span>Pause All</span></button>
        <button class="glass c-emerald tb-btn" id="resumeAllBtn" title="Resume paused/failed"><svg class="i"><use href="#i-play"/></svg><span>Resume</span></button>
        <button class="glass c-coral tb-btn" id="cancelAllBtn" title="Cancel all active/queued/paused"><svg class="i"><use href="#i-stop"/></svg><span>Cancel All</span></button>
        <button class="glass c-surface tb-btn" id="purgeDoneBtn" title="Clear finished downloads"><svg class="i"><use href="#i-sweep"/></svg><span>Purge</span></button>
        <button class="glass c-surface tb-btn" id="fullscreenBtn" title="Toggle Fullscreen (F)" aria-label="Toggle fullscreen"><svg class="i"><use id="fsIco" href="#i-fullscreen"/></svg></button>
      </div>
    </header>

    <!-- Primary Content Surface -->
    <main class="glass c-surface content-surface boot-inflate">
      <!-- VIEW 1: Downloads -->
      <section class="view active" id="view-downloads">
        <div class="dl-scroll">
          <table class="dl-table">
            <thead>
              <tr>
                <th>FILE</th>
                <th>STATUS</th>
                <th>PROGRESS</th>
                <th>SPEED</th>
                <th>SIZE</th>
                <th>ETA</th>
                <th>ACTIONS</th>
              </tr>
            </thead>
            <tbody id="dlBody"></tbody>
          </table>
        </div>
        <div class="empty-state" id="dlEmpty" style="display:none">
          <div id="dlEmptyMsg">No downloads yet.</div>
          <button class="glass c-indigo tb-btn" id="emptyAddBtn"><svg class="i"><use href="#i-add"/></svg>Add Download</button>
        </div>
      </section>

      <!-- VIEW 2: Queues -->
      <section class="view" id="view-queues">
        <div class="pad-view">
          <div class="sec-head">
            <div><h3>Download Queues</h3><div class="sec-desc">Isolate concurrency, priority, directories, and bandwidth caps per pool.</div></div>
            <button class="glass c-indigo tb-btn" id="addQueueBtn"><svg class="i"><use href="#i-add"/></svg>New Queue</button>
          </div>
          <div class="card-grid" id="queueGrid"></div>
        </div>
      </section>

      <!-- VIEW 3: Schedules -->
      <section class="view" id="view-schedules">
        <div class="pad-view">
          <div class="sec-head">
            <div><h3>Automated Schedules</h3><div class="sec-desc">Trigger timed downloads or resume queues at specific times or intervals.</div></div>
            <button class="glass c-indigo tb-btn" id="addSchedBtn"><svg class="i"><use href="#i-add"/></svg>New Schedule</button>
          </div>
          <div class="card-grid" id="schedGrid"></div>
          <div class="empty-state" id="schedEmpty" style="display:none">
            <div>No schedules configured yet.</div>
          </div>
        </div>
      </section>

      <!-- VIEW 4: MCP & Events -->
      <section class="view" id="view-events">
        <div class="pad-view">
          <div class="sec-head">
            <div><h3>Event Stream & MCP Audit</h3><div class="sec-desc">Real-time SQLite event log of downloads, schedules, hooks, and agent actions.</div></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
              <div class="seg-filter" id="evFilterGroup">
                <button class="seg-fbtn active" data-evf="all">All</button>
                <button class="seg-fbtn" data-evf="job">Jobs</button>
                <button class="seg-fbtn" data-evf="schedule">Schedules</button>
                <button class="seg-fbtn" data-evf="error">Errors</button>
              </div>
              <button class="glass c-surface tb-btn" id="refreshEvBtn"><svg class="i"><use href="#i-retry"/></svg>Refresh</button>
              <button class="glass c-cyan tb-btn" id="exportEvBtn"><svg class="i"><use href="#i-copy"/></svg>Copy JSON</button>
            </div>
          </div>
          <div class="event-list" id="eventList"></div>
          <div class="empty-state" id="evEmpty" style="display:none">
            <div>No matching events recorded yet.</div>
          </div>
        </div>
      </section>

      <!-- VIEW 5: Dedicated Settings -->
      <section class="view" id="view-settings">
        <div class="pad-view">
          <div class="sec-head">
            <div><h3>Settings & Preferences</h3><div class="sec-desc">Customize Sea Glass appearance, engine configuration, domain rules, and MCP bridge.</div></div>
          </div>

          <div class="settings-grid">
            <!-- Appearance & Themes -->
            <div class="set-box">
              <h4><svg class="i"><use href="#i-palette"/></svg>Sea Glass Themes</h4>
              <div class="theme-grid" id="themeGrid"></div>
              <div class="set-row">
                <div><div class="set-row-lbl">Lunar Pointer Spotlight</div><div class="set-row-sub">Aimable radial beam that illuminates nearby glass</div></div>
                <button class="switch" id="swSpotlight" aria-label="Toggle spotlight"></button>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Tactile Glass Audio</div><div class="set-row-sub">Synthesized harmonic glass clicks and chimes</div></div>
                <button class="switch on" id="swAudio" aria-label="Toggle glass audio"></button>
              </div>
            </div>

            <!-- Download Engine -->
            <div class="set-box">
              <h4><svg class="i"><use href="#i-settings"/></svg>Download Engine</h4>
              <div class="set-row">
                <div><div class="set-row-lbl">Max Concurrent Downloads</div><div class="set-row-sub">Parallel active transfers across queues</div></div>
                <div class="stepper-inline">
                  <button class="step-btn" id="concDec" aria-label="Decrease concurrency">−</button>
                  <span class="mono" id="concVal" style="min-width:24px;text-align:center;font-weight:700">-</span>
                  <button class="step-btn" id="concInc" aria-label="Increase concurrency">+</button>
                </div>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Default Connections</div><div class="set-row-sub">Multi-segment streams per HTTP download</div></div>
                <div class="stepper-inline">
                  <button class="step-btn" id="defConnDec" aria-label="Decrease default connections">−</button>
                  <span class="mono" id="defConnVal" style="min-width:24px;text-align:center;font-weight:700">4</span>
                  <button class="step-btn" id="defConnInc" aria-label="Increase default connections">+</button>
                </div>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Default Backend</div><div class="set-row-sub" id="backendAvailSub">Probing engines…</div></div>
                <div class="field" style="width:146px">
                  <select id="defBackendSel">
                    <option value="auto">auto</option>
                    <option value="http">http (native)</option>
                    <option value="aria2">aria2</option>
                    <option value="ytdlp">yt-dlp</option>
                    <option value="qbittorrent">qbittorrent</option>
                  </select>
                </div>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Global Bandwidth Cap</div><div class="set-row-sub">Throttle total speed across all queues</div></div>
                <div class="field" style="width:146px">
                  <select id="globalCapSel">
                    <option value="0">Unlimited</option>
                    <option value="5242880">5 MB/s</option>
                    <option value="12582912">12 MB/s (Eco)</option>
                    <option value="26214400">25 MB/s</option>
                    <option value="52428800">50 MB/s</option>
                    <option value="104857600">100 MB/s</option>
                  </select>
                </div>
              </div>
              <div class="field">
                <label for="defDirInput">Default Save Directory</label>
                <div style="display:flex;gap:8px">
                  <input id="defDirInput" class="mono" type="text" placeholder="~/Downloads" style="flex:1;min-width:0">
                  <button class="glass c-indigo tb-btn" id="saveDirBtn" style="height:36px">Save</button>
                </div>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Auto-Categorize Downloads</div><div class="set-row-sub">Sort into Video, Archive, Program, Document…</div></div>
                <button class="switch on" id="swAutoCat" aria-label="Toggle auto categorize"></button>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Duplicate URL Policy</div><div class="set-row-sub">Smart FDM-style resume/skip or rename/overwrite</div></div>
                <div class="field" style="width:158px">
                  <select id="dupPolicySel">
                    <option value="smart">smart (FDM)</option>
                    <option value="resume">resume existing</option>
                    <option value="skip">skip duplicate</option>
                    <option value="rename">rename file</option>
                    <option value="overwrite">overwrite</option>
                    <option value="error">reject error</option>
                  </select>
                </div>
              </div>
              <div class="set-row">
                <div><div class="set-row-lbl">Proxy Mode</div><div class="set-row-sub">System SOCKS5/HTTP, direct, or custom proxy</div></div>
                <div class="field" style="width:158px">
                  <select id="proxyModeSel">
                    <option value="system">system</option>
                    <option value="direct">direct (no proxy)</option>
                    <option value="custom">custom URL</option>
                  </select>
                </div>
              </div>
              <div class="field" id="proxyUrlRow">
                <label for="proxyUrlInput">Custom Proxy URL</label>
                <div style="display:flex;gap:8px">
                  <input id="proxyUrlInput" class="mono" type="text" placeholder="socks5://127.0.0.1:20315 or http://..." style="flex:1;min-width:0">
                  <button class="glass c-cyan tb-btn" id="saveProxyBtn" type="button" style="height:36px">Apply</button>
                </div>
              </div>
            </div>

            <!-- Per-Domain Rate Limits & Auth -->
            <div class="set-box" style="grid-column:1 / -1">
              <h4><svg class="i"><use href="#i-shield"/></svg>Domain Rules (Rate Limits & Credentials)</h4>
              <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px">
                <div>
                  <div class="set-row-lbl" style="margin-bottom:8px">Active Domain Limits & Auth</div>
                  <div class="domain-list" id="domainRulesList">
                    <div style="font-size:12px;opacity:.55">No domain rules set.</div>
                  </div>
                </div>
                <form id="domainRuleForm" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;align-content:start">
                  <div class="field"><label for="domHost">Domain</label><input id="domHost" class="mono" placeholder="cdn.example.com" required></div>
                  <div class="field"><label for="domRate">Rate Limit (KB/s, 0=none)</label><input id="domRate" class="mono" type="number" min="0" placeholder="0"></div>
                  <div class="field"><label for="domUser">Username (optional)</label><input id="domUser" placeholder="user"></div>
                  <div class="field"><label for="domPass">Password (optional)</label><input id="domPass" type="password" placeholder="••••••"></div>
                  <div class="field" style="grid-column:1 / -1"><label for="domCookie">Cookie Header (optional)</label><input id="domCookie" class="mono" placeholder="session=abc123"></div>
                  <div style="grid-column:1 / -1;display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:2px">
                    <label style="display:inline-flex;align-items:center;gap:7px;font-size:12px;opacity:.8;cursor:pointer">
                      <input type="checkbox" id="domInsecure"> Allow self-signed TLS
                    </label>
                    <button type="submit" class="glass c-cyan tb-btn" style="height:34px">Apply Rule</button>
                  </div>
                </form>
              </div>
            </div>

            <!-- MCP & API Bridge -->
            <div class="set-box" style="grid-column:1 / -1">
              <h4><svg class="i"><use href="#i-bot"/></svg>Daemon Auth & MCP Agent Bridge</h4>
              <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px">
                <div style="display:flex;flex-direction:column;gap:12px">
                  <div class="field">
                    <label for="tokenInput">Bearer Auth Token</label>
                    <div style="display:flex;gap:8px;flex-wrap:wrap">
                      <input class="mono" id="tokenInput" type="password" placeholder="Paste token from opendl.token" style="flex:1;min-width:160px">
                      <button class="glass c-surface tb-btn" id="toggleTokVisBtn" type="button">Show</button>
                      <button class="glass c-indigo tb-btn" id="applyTokenBtn" type="button">Apply</button>
                      <button class="glass c-cyan tb-btn" id="copyTokenBtn" type="button"><svg class="i"><use href="#i-copy"/></svg>Copy</button>
                      <button class="glass c-coral tb-btn" id="rotateTokenBtn" type="button" title="Generate and save a new daemon token">Rotate</button>
                    </div>
                  </div>
                  <div class="set-row">
                    <div><div class="set-row-lbl">Live Telemetry Polling</div><div class="set-row-sub">Pause or resume live browser updates</div></div>
                    <button class="switch on" id="swConn" aria-label="Toggle live polling"></button>
                  </div>
                  <div class="set-row">
                    <div><div class="set-row-lbl">Daemon Control</div><div class="set-row-sub mono" id="daemonMetaLbl">v- · db: -</div></div>
                    <button class="glass c-coral tb-btn" id="stopDaemonBtn" style="height:32px;padding:0 12px">Stop Daemon</button>
                  </div>
                </div>
                <div>
                  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;flex-wrap:wrap">
                    <span style="font-size:11px;font-weight:700;letter-spacing:.08em;opacity:.62">CLAUDE / CURSOR / OPENCODE MCP CONFIG</span>
                    <div style="display:flex;gap:6px;align-items:center">
                      <div class="seg-filter" id="mcpModeGroup">
                        <button class="seg-fbtn active" data-mcpmode="stdio" type="button">stdio</button>
                        <button class="seg-fbtn" data-mcpmode="http" type="button">http</button>
                      </div>
                      <button class="glass c-indigo tb-btn" style="height:28px;font-size:11.5px;padding:0 10px" id="copyMcpBtn" type="button">Copy JSON</button>
                    </div>
                  </div>
                  <pre class="code-box mono" id="mcpSnippet"></pre>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<!-- ═════════════ Modal: Add Download (Single + Batch + Advanced) ═════════════ -->
<div class="modal-wrap" id="addModal">
  <div class="glass c-surface modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <div>
        <div style="font-size:11px;font-weight:700;letter-spacing:.1em;opacity:.56">NEW TRANSFER</div>
        <h3 style="font-size:18px;font-weight:700;margin-top:2px">Add Download</h3>
      </div>
      <button class="ico-btn" data-close="addModal" aria-label="Close"><svg class="i"><use href="#i-close"/></svg></button>
    </div>

    <div class="seg-tabs">
      <button class="seg-tab active" data-addmode="single" type="button">Single URL / Magnet</button>
      <button class="seg-tab" data-addmode="batch" type="button">Batch List</button>
    </div>

    <div id="addSinglePane">
      <div class="field" style="margin-bottom:12px">
        <label for="urlInput">Download URL or Magnet Link</label>
        <input id="urlInput" class="mono" type="text" placeholder="https://releases.example.org/model-q4.gguf">
      </div>
    </div>

    <div id="addBatchPane" style="display:none">
      <div class="field" style="margin-bottom:12px">
        <label for="batchArea">Multiple Links (one per line)</label>
        <textarea id="batchArea" rows="4" class="mono" placeholder="https://cdn.example.org/dataset-part1.tar.zst&#10;https://cdn.example.org/dataset-part2.tar.zst"></textarea>
      </div>
    </div>

    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-bottom:10px">
      <div class="field">
        <label for="optDir">Save Directory</label>
        <input id="optDir" class="mono" type="text" placeholder="Default download dir">
      </div>
      <div class="field">
        <label for="optQueue">Queue</label>
        <select id="optQueue"><option value="default">default</option></select>
      </div>
      <div class="field">
        <label for="optSegs">Parallel Connections</label>
        <input id="optSegs" class="mono" type="number" min="1" max="32" value="4">
      </div>
      <div class="field">
        <label for="optLimit">Per-File Speed Cap</label>
        <select id="optLimit">
          <option value="0" selected>Unlimited</option>
          <option value="524288">512 KB/s</option>
          <option value="2097152">2 MB/s</option>
          <option value="5242880">5 MB/s</option>
          <option value="15728640">15 MB/s</option>
          <option value="52428800">50 MB/s</option>
        </select>
      </div>
    </div>

    <button class="adv-toggle" id="toggleAddAdvBtn" type="button">▸ Advanced Options (backend, checksum, priority, extract…)</button>
    <div class="adv-pane" id="addAdvPane">
      <div class="field">
        <label for="optFilename">Custom Filename</label>
        <input id="optFilename" class="mono" type="text" placeholder="Auto-detect">
      </div>
      <div class="field">
        <label for="optBackend">Backend</label>
        <select id="optBackend">
          <option value="">auto</option>
          <option value="http">http</option>
          <option value="aria2">aria2</option>
          <option value="ytdlp">ytdlp</option>
          <option value="qbittorrent">qbittorrent</option>
        </select>
      </div>
      <div class="field">
        <label for="optPriority">Priority</label>
        <input id="optPriority" class="mono" type="number" value="0">
      </div>
      <div class="field">
        <label for="optOnDup">On Duplicate URL</label>
        <select id="optOnDup">
          <option value="policy">policy (global default)</option>
          <option value="smart">smart (FDM resume/skip)</option>
          <option value="resume">resume existing</option>
          <option value="skip">skip existing</option>
          <option value="rename">rename copy</option>
          <option value="overwrite">overwrite</option>
          <option value="error">reject error</option>
        </select>
      </div>
      <div class="field">
        <label for="optCategory">Category</label>
        <input id="optCategory" placeholder="Auto-categorize">
      </div>
      <div class="field">
        <label for="optChecksum">Checksum</label>
        <input id="optChecksum" class="mono" placeholder="Expected hash (optional)">
      </div>
      <div class="field">
        <label for="optCsumType">Checksum Algorithm</label>
        <select id="optCsumType">
          <option value="sha256">sha256</option>
          <option value="sha1">sha1</option>
          <option value="md5">md5</option>
          <option value="sha512">sha512</option>
        </select>
      </div>
      <div class="field" style="grid-column:1 / -1">
        <label for="optMirrors">Mirrors (comma-separated URLs)</label>
        <input id="optMirrors" class="mono" placeholder="https://mirror1.example/file, https://mirror2.example/file">
      </div>
      <div class="field" style="grid-column:1 / -1">
        <label for="optWebhook">Completion Webhook URL</label>
        <input id="optWebhook" class="mono" placeholder="https://hooks.example.org/opendl">
      </div>
      <label style="grid-column:1 / -1;display:inline-flex;align-items:center;gap:8px;font-size:12.5px;opacity:.85;cursor:pointer">
        <input type="checkbox" id="optExtract"> Auto-extract archive after completion
      </label>
    </div>

    <div style="display:flex;justify-content:flex-end;gap:8px">
      <button class="glass c-surface tb-btn" data-close="addModal" type="button">Cancel</button>
      <button class="glass c-indigo tb-btn" id="confirmAddBtn" type="button"><svg class="i"><use href="#i-add"/></svg>Start Download</button>
    </div>
  </div>
</div>

<!-- ═════════════ Modal: Queue Editor ═════════════ -->
<div class="modal-wrap" id="queueModal">
  <div class="glass c-surface modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <div>
        <div style="font-size:11px;font-weight:700;letter-spacing:.1em;opacity:.56">QUEUE POOL</div>
        <h3 style="font-size:18px;font-weight:700;margin-top:2px" id="qModalTitle">New Queue</h3>
      </div>
      <button class="ico-btn" data-close="queueModal" aria-label="Close"><svg class="i"><use href="#i-close"/></svg></button>
    </div>
    <form id="qForm" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px">
      <div class="field"><label for="qName">Queue Name</label><input id="qName" class="mono" required placeholder="nightly"></div>
      <div class="field"><label for="qConc">Concurrency</label><input id="qConc" class="mono" type="number" min="1" max="32" value="4"></div>
      <div class="field"><label for="qPriority">Priority</label><input id="qPriority" class="mono" type="number" value="0"></div>
      <div class="field"><label for="qLimitKB">Speed Limit (KB/s, 0=none)</label><input id="qLimitKB" class="mono" type="number" min="0" value="0"></div>
      <div class="field" style="grid-column:1 / -1"><label for="qDir">Default Directory (optional)</label><input id="qDir" class="mono" placeholder="Leave blank for global dir"></div>
      <div class="field"><label for="qOnSuccess">On Success Hook (cmd)</label><input id="qOnSuccess" class="mono" placeholder="Optional shell command"></div>
      <div class="field"><label for="qOnStop">On Stop Hook (cmd)</label><input id="qOnStop" class="mono" placeholder="Optional shell command"></div>
      <div style="grid-column:1 / -1;display:flex;justify-content:flex-end;gap:8px;margin-top:8px">
        <button class="glass c-surface tb-btn" data-close="queueModal" type="button">Cancel</button>
        <button class="glass c-indigo tb-btn" type="submit">Save Queue</button>
      </div>
    </form>
  </div>
</div>

<!-- ═════════════ Modal: Schedule Creator ═════════════ -->
<div class="modal-wrap" id="schedModal">
  <div class="glass c-surface modal">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <div>
        <div style="font-size:11px;font-weight:700;letter-spacing:.1em;opacity:.56">AUTOMATION</div>
        <h3 style="font-size:18px;font-weight:700;margin-top:2px">New Schedule</h3>
      </div>
      <button class="ico-btn" data-close="schedModal" aria-label="Close"><svg class="i"><use href="#i-close"/></svg></button>
    </div>
    <form id="sForm" style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px">
      <div class="field">
        <label for="sKind">Kind</label>
        <select id="sKind">
          <option value="daily">daily</option>
          <option value="at">at (one-shot)</option>
          <option value="weekly">weekly</option>
          <option value="interval">interval</option>
        </select>
      </div>
      <div class="field" id="sAtField"><label for="sAt">Time / ISO Timestamp</label><input id="sAt" class="mono" placeholder="02:00 or 2026-12-01T02:00"></div>
      <div class="field" id="sIntField" style="display:none"><label for="sInt">Interval (seconds)</label><input id="sInt" class="mono" type="number" min="5" value="3600"></div>
      <div class="field" id="sDaysField" style="grid-column:1 / -1;display:none">
        <label>Days of Week</label>
        <div class="day-pills" id="sDayPills">
          <button type="button" class="day-pill" data-day="0">Mon</button>
          <button type="button" class="day-pill" data-day="1">Tue</button>
          <button type="button" class="day-pill" data-day="2">Wed</button>
          <button type="button" class="day-pill" data-day="3">Thu</button>
          <button type="button" class="day-pill" data-day="4">Fri</button>
          <button type="button" class="day-pill" data-day="5">Sat</button>
          <button type="button" class="day-pill" data-day="6">Sun</button>
        </div>
      </div>
      <div class="field"><label for="sTarget">Target Queue or Job ID</label><input id="sTarget" class="mono" value="default"></div>
      <div class="field"><label for="sQueue">Queue (for new URL)</label><select id="sQueue"><option value="default">default</option></select></div>
      <div class="field"><label for="sStart">Window Start (HH:MM)</label><input id="sStart" class="mono" placeholder="Optional"></div>
      <div class="field"><label for="sStop">Window Stop (HH:MM)</label><input id="sStop" class="mono" placeholder="Optional"></div>
      <div class="field"><label for="sTz">Timezone</label><input id="sTz" class="mono" value="local" placeholder="local or UTC"></div>
      <div class="field" style="grid-column:1 / -1"><label for="sUrl">Download URL (leave blank to resume paused jobs in target)</label><input id="sUrl" class="mono" placeholder="https://example.com/nightly-dump.tar.gz"></div>
      <div style="grid-column:1 / -1;display:flex;justify-content:flex-end;gap:8px;margin-top:8px">
        <button class="glass c-surface tb-btn" data-close="schedModal" type="button">Cancel</button>
        <button class="glass c-indigo tb-btn" type="submit">Add Schedule</button>
      </div>
    </form>
  </div>
</div>

<!-- ═════════════ Modal: Daemon Token Auth ═════════════ -->
<div class="modal-wrap" id="authModal">
  <div class="glass c-surface modal" style="width:min(460px,100%)">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
      <div>
        <div style="font-size:11px;font-weight:700;letter-spacing:.1em;opacity:.56">AUTHENTICATION</div>
        <h3 style="font-size:18px;font-weight:700;margin-top:2px">Daemon Bearer Token</h3>
      </div>
      <button class="ico-btn" data-close="authModal" aria-label="Close"><svg class="i"><use href="#i-close"/></svg></button>
    </div>
    <p style="font-size:13px;opacity:.75;margin-bottom:14px;line-height:1.5">
      Paste the bearer token from your <code class="mono">opendl.token</code> file or <code class="mono">opendl token</code> CLI output.
    </p>
    <form id="tokenForm" style="display:flex;flex-direction:column;gap:12px">
      <div class="field">
        <label for="authTokenInput">Bearer Token</label>
        <input id="authTokenInput" class="mono" type="password" placeholder="Paste token…" autocomplete="off">
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px">
        <button class="glass c-surface tb-btn" data-close="authModal" type="button">Cancel</button>
        <button class="glass c-indigo tb-btn" type="submit">Save & Connect</button>
      </div>
    </form>
  </div>
</div>

<!-- ═════════════ Modal: Confirm Action (Remove / Cancel All / Purge / Stop) ═════════════ -->
<div class="modal-wrap" id="confirmModal">
  <div class="glass c-surface modal" style="width:min(440px,100%)">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
      <h3 style="font-size:17px;font-weight:700" id="confirmTitle">Confirm Action</h3>
      <button class="ico-btn" data-close="confirmModal" aria-label="Close"><svg class="i"><use href="#i-close"/></svg></button>
    </div>
    <p id="confirmMsg" style="font-size:13.5px;opacity:.8;line-height:1.5;margin-bottom:14px"></p>
    <label id="confirmCheckWrap" style="display:none;align-items:center;gap:8px;font-size:13px;margin-bottom:16px;cursor:pointer;padding:10px 12px;border-radius:12px;background:var(--inset-bg, rgba(4,7,16,.42));border:1px solid var(--border-sub, rgba(255,255,255,.08))">
      <input type="checkbox" id="confirmCheck">
      <span id="confirmCheckLbl">Also delete downloaded file from disk</span>
    </label>
    <div style="display:flex;justify-content:flex-end;gap:8px">
      <button class="glass c-surface tb-btn" data-close="confirmModal" type="button">Cancel</button>
      <button class="glass c-coral tb-btn" id="confirmOkBtn" type="button">Confirm</button>
    </div>
  </div>
</div>

<!-- ═════════════ Slide-Over Transfer Inspector ═════════════ -->
<div class="drawer-backdrop" id="drawerBg"></div>
<aside class="glass c-surface drawer" id="drawer" aria-hidden="true">
  <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px">
    <div style="min-width:0">
      <div style="font-size:11px;font-weight:700;letter-spacing:.1em;opacity:.56">TRANSFER INSPECTOR</div>
      <div id="drTitle" style="font-size:16px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px">—</div>
    </div>
    <button class="ico-btn" id="drClose" aria-label="Close inspector"><svg class="i"><use href="#i-close"/></svg></button>
  </div>

  <div style="font-size:11.5px;font-weight:700;opacity:.65;display:flex;justify-content:space-between">
    <span>PARALLEL SEGMENT MAP</span>
    <span class="mono" id="drSegLbl">-</span>
  </div>
  <div class="chunk-grid" id="drChunks"></div>

  <div class="kv-list" id="drMeta"></div>

  <div id="drChecksumBox" class="dr-panel" style="display:none;font-size:12px"></div>

  <!-- Speed Limit + Edit Job Panel -->
  <div class="dr-panel">
    <div style="font-size:11px;font-weight:700;letter-spacing:.08em;opacity:.6;margin-bottom:8px">TRANSFER CONTROLS</div>
    <div style="display:grid;grid-template-columns:1fr auto;gap:8px;align-items:end;margin-bottom:10px">
      <div class="field">
        <label for="drLimitKB">Speed Limit (KB/s, 0=unlimited)</label>
        <input id="drLimitKB" class="mono" type="number" min="0" placeholder="0">
      </div>
      <button class="glass c-cyan tb-btn" id="drApplyLimitBtn" style="height:36px" type="button">Set Cap</button>
    </div>
    <div style="display:grid;grid-template-columns:1fr 80px;gap:8px;margin-bottom:8px">
      <div class="field">
        <label for="drEditQueue">Queue</label>
        <select id="drEditQueue"></select>
      </div>
      <div class="field">
        <label for="drEditPrio">Priority</label>
        <input id="drEditPrio" class="mono" type="number" value="0">
      </div>
    </div>
    <div style="display:flex;justify-content:flex-end">
      <button class="glass c-surface tb-btn" id="drSaveEditBtn" style="height:32px;font-size:12px" type="button">Save Queue / Priority</button>
    </div>
  </div>

  <div style="display:flex;gap:8px;margin-top:16px;flex-wrap:wrap">
    <button class="glass c-indigo tb-btn" id="drToggleBtn" type="button">Pause</button>
    <button class="glass c-cyan tb-btn" id="drRetryBtn" type="button" style="display:none"><svg class="i"><use href="#i-retry"/></svg>Retry</button>
    <button class="glass c-emerald tb-btn" id="drVerifyBtn" type="button" style="display:none"><svg class="i"><use href="#i-shield"/></svg>Verify Hash</button>
    <button class="glass c-surface tb-btn" id="drCopyBtn" type="button"><svg class="i"><use href="#i-copy"/></svg>Copy URL</button>
    <button class="glass c-coral tb-btn" id="drCancelBtn" type="button" style="display:none"><svg class="i"><use href="#i-stop"/></svg>Cancel</button>
    <button class="glass c-coral tb-btn" id="drDelBtn" type="button"><svg class="i"><use href="#i-trash"/></svg>Remove</button>
  </div>
</aside>

<div class="glass c-surface toast" id="toast" role="status"><span id="tMsg"></span><button id="tAct" type="button"></button></div>

<script>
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

function strokeColorFor(status){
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

function buildRowActionsHtml(j){
  const st = j.status;
  const isAct = st === 'active', isPaused = st === 'paused', isQueued = st === 'queued';
  const canPause = isAct || isQueued;
  const canResume = isPaused;
  const canRetry = st === 'failed' || st === 'canceled';
  const canCancel = isAct || isQueued || isPaused;
  return `
    ${canPause ? `<button class="ico-btn" type="button" data-act="pause" data-id="${esc(j.id)}" title="Pause"><svg class="i"><use href="#i-pause"/></svg></button>` : ''}
    ${canResume ? `<button class="ico-btn" type="button" data-act="resume" data-id="${esc(j.id)}" title="Resume"><svg class="i"><use href="#i-play"/></svg></button>` : ''}
    ${canRetry ? `<button class="ico-btn" type="button" data-act="retry" data-id="${esc(j.id)}" title="Retry"><svg class="i"><use href="#i-retry"/></svg></button>` : ''}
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

  const subKey = `${j.queue}|${j.connections}|${j.backend}|${j.category||''}|${(j.meta&&j.meta.origin)||''}`;
  if(tr.dataset.subKey !== subKey){
    tr.dataset.subKey = subKey;
    const cat = j.category ? `<span class="cat-tag">${esc(j.category)}</span>` : '';
    tr.querySelector('.file-sub').innerHTML = `${originTagHtml(j)}${cat}<span>${esc(j.queue)}</span><span>· ${esc(j.connections)}x · ${esc(j.backend)}</span>`;
  }

  const errEl = tr.querySelector('.file-err');
  if(j.error){
    errEl.style.display = 'block';
    if(errEl.textContent !== j.error){ errEl.textContent = j.error; errEl.title = j.error; }
  } else {
    errEl.style.display = 'none';
  }

  const pill = tr.querySelector('.status-pill');
  const pillCls = 'status-pill st-' + j.status;
  if(pill.className !== pillCls) pill.className = pillCls;
  if(pill.textContent !== j.status) pill.textContent = j.status;

  const targetPct = Math.min(100, Math.max(0, Number(j.progress) || 0));
  if(!state.visualPct.has(j.id)) state.visualPct.set(j.id, targetPct);
  const visPct = state.visualPct.get(j.id);
  tr.querySelector('.js-pct').textContent = targetPct.toFixed(1) + '%';
  tr.querySelector('.js-done').textContent = fmtBytes(j.downloaded);

  const wave = tr.querySelector('.dl-wave');
  wave.dataset.wid = j.id;
  wave.setAttribute('stroke', strokeColorFor(j.status));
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

  if(tr.dataset.actStatus !== j.status){
    tr.dataset.actStatus = j.status;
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
          args: ['--http', '--port', '8000', '--root', dir, '--db', db, '--token', '<OPENDL_MCP_TOKEN>']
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
  const originTxt = meta.origin === 'mcp' ? `MCP Agent (${meta.actor || 'opendl-mcp'})` : (meta.origin === 'human' ? 'Human (Web UI)' : 'OpenDL');
  const kvRows = [
    ['ID', j.id],
    ['Status', j.status],
    ['Origin', originTxt],
    ['Queue', `${j.queue} (prio ${j.priority ?? 0})`],
    ['Engine', `${j.backend} (${j.protocol})`],
    ['Category', j.category || '—'],
    ['Save Path', j.dest || '—'],
    ['Transferred', `${fmtBytes(j.downloaded)} / ${j.total ? fmtBytes(j.total) : '?'} (${(j.progress||0).toFixed(1)}%)`],
    ['Speed / ETA', j.status === 'active' ? `${fmtSpeed(j.speed)} · ETA ${fmtEta(j)}` : '—'],
    ['Speed Cap', j.speed_limit ? fmtSpeed(j.speed_limit) : 'Unlimited'],
    ['Checksum', j.checksum ? `${j.checksum_type}: ${j.checksum}` : 'None'],
    ['Error', j.error || '—'],
    ['URL', j.url]
  ];
  $('#drMeta').innerHTML = kvRows.map(([k, v]) =>
    `<div class="kv"><span>${esc(k)}</span><span class="mono"${k==='Error'&&j.error?' style="color:var(--cor-acc)"':''}>${esc(v)}</span></div>`
  ).join('');

  if($('#drawer').dataset.jobId !== j.id){
    $('#drawer').dataset.jobId = j.id;
    $('#drLimitKB').value = j.speed_limit ? Math.round(j.speed_limit / KB) : 0;
    populateQueueSelects();
    $('#drEditQueue').value = j.queue || 'default';
    $('#drEditPrio').value = j.priority ?? 0;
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
  $('#drRetryBtn').style.display = (st === 'failed' || st === 'canceled') ? 'inline-flex' : 'none';
  $('#drVerifyBtn').style.display = st === 'completed' ? 'inline-flex' : 'none';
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
</script>
</body>
</html>
"""
