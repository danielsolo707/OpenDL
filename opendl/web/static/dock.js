/* Sea Glass Bottom Inspector Dock Controller (Progress · Connections · Overview · Events) */
(function(){
  'use strict';

  const KB = 1024;
  let blockMap = null;
  let highlightConnId = null;

  function $(sel){ return document.querySelector(sel); }
  function esc(s){
    return String(s == null ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }
  function fmtB(n){
    n = Number(n) || 0;
    if(n < KB) return n + ' B';
    const u = ['KB','MB','GB','TB'];
    let i = -1;
    do { n /= KB; i++; } while(n >= KB && i < u.length - 1);
    return (n >= 100 ? n.toFixed(0) : n >= 10 ? n.toFixed(1) : n.toFixed(2)) + ' ' + u[i];
  }
  function fmtSpd(b){ return b > 0 ? fmtB(b) + '/s' : '0 B/s'; }

  function init(){
    const dock = $('#bottomDock');
    const canvas = $('#dockBlockCanvas');
    const tt = $('#dockBlockTooltip');
    if(!dock || !canvas) return;

    const savedH = parseInt(localStorage.getItem('opendl_dock_h') || '0', 10);
    if(savedH >= 184 && savedH <= window.innerHeight * 0.62){
      dock.style.height = savedH + 'px';
    }

    if(window.OpenDLProgressMap){
      blockMap = new window.OpenDLProgressMap.SeaGlassBlockMap(canvas, tt);
    }

    const resizer = $('#dockResizer');
    if(resizer){
      let dragging = false, startY = 0, startH = 0;
      resizer.addEventListener('pointerdown', e => {
        dragging = true;
        startY = e.clientY;
        startH = dock.getBoundingClientRect().height;
        resizer.classList.add('dragging');
        resizer.setPointerCapture(e.pointerId);
        e.preventDefault();
      });
      resizer.addEventListener('pointermove', e => {
        if(!dragging) return;
        const maxH = Math.round(window.innerHeight * 0.56);
        const nextH = Math.max(184, Math.min(maxH, Math.round(startH + (startY - e.clientY))));
        dock.style.height = nextH + 'px';
        if(blockMap) blockMap.resize();
      });
      const endDrag = () => {
        if(!dragging) return;
        dragging = false;
        resizer.classList.remove('dragging');
        localStorage.setItem('opendl_dock_h', String(Math.round(dock.getBoundingClientRect().height)));
        if(blockMap) blockMap.resize();
      };
      resizer.addEventListener('pointerup', endDrag);
      resizer.addEventListener('pointercancel', endDrag);
      resizer.addEventListener('dblclick', () => {
        dock.style.height = '256px';
        localStorage.setItem('opendl_dock_h', '256');
        if(blockMap) blockMap.resize();
      });
    }

    // Connections row click -> jump to Progress and highlight that connection's range
    const connsBody = $('#dockConnsBody');
    if(connsBody){
      connsBody.addEventListener('click', e => {
        const row = e.target.closest('tr[data-cid]');
        if(!row) return;
        const cid = parseInt(row.dataset.cid, 10);
        highlightConnId = (highlightConnId === cid) ? null : cid;
        if(blockMap) blockMap.setHighlightConn(highlightConnId);
        if(window._opendlSetInspectorTab) window._opendlSetInspectorTab('progress');
      });
    }
  }

  function syncProgView(){
    if(blockMap){
      requestAnimationFrame(() => blockMap.resize());
    }
  }

  function renderProgressTab(j){
    const tr = j.transfer || {};
    const st = j.status || 'queued';
    const total = Number(tr.total || j.total || 0);
    const dl = Number(tr.downloaded || j.downloaded || 0);
    const actC = Number(tr.active_connections || 0);
    const maxC = Number(tr.max_connections || j.connections || 1);

    if(blockMap){
      blockMap.update(j, tr);
    }

    const noteEl = $('#dockBlockNote');
    if(noteEl){
      const m = blockMap ? blockMap.map : null;
      let noteTxt = '';
      let isWarn = false;
      if(tr.waiting_network){
        noteTxt = tr.state_note || 'Waiting for network…';
        isWarn = true;
      } else if(tr.state_note){
        noteTxt = tr.state_note;
        isWarn = /warn|limit|offline|live/i.test(noteTxt);
      } else if(total <= 0 && (st === 'active' || dl > 0)){
        noteTxt = `Streaming · ${fmtB(dl)} (no Content-Length)`;
        isWarn = true;
      } else {
        const parts = [];
        if(m) parts.push(`${m.doneBlocks.toLocaleString()}/${m.totalBlocks.toLocaleString()} blocks`);
        if(st === 'active') parts.push(`${actC}/${maxC} conns`);
        if(tr.supports_ranges === false && maxC > 1) parts.push('single stream');
        noteTxt = parts.join(' · ');
      }
      noteEl.textContent = noteTxt;
      noteEl.className = 'bm-note mono' + (isWarn ? ' warn' : '');
    }
  }

  function renderConnectionsTab(j){
    const tr = j.transfer || {};
    const conns = Array.isArray(tr.connections) ? tr.connections : [];
    const totalSpd = conns.reduce((acc, c) => acc + (Number(c.speed) || 0), 0);

    const banner = $('#dockConnsBanner');
    if(banner){
      const reason = tr.waiting_network ? (tr.state_note || 'Waiting for network…') : (tr.single_reason || tr.state_note || '');
      if(reason){
        banner.textContent = reason;
        banner.classList.add('show');
      } else {
        banner.classList.remove('show');
      }
    }

    const tbody = $('#dockConnsBody');
    if(!tbody) return;
    if(!conns.length){
      const emptyMsg = j.status === 'completed'
        ? 'Completed — no active connections.'
        : j.status === 'paused'
          ? 'Paused — resume to view live connections.'
          : j.status === 'queued'
            ? 'Waiting in queue.'
            : 'No active connections.';
      tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;opacity:.55;padding:16px">${esc(emptyMsg)}</td></tr>`;
      return;
    }
    tbody.innerHTML = conns.map(c => {
      const s = Number(c.start) || 0;
      const e = Number(c.end);
      const d = Number(c.downloaded) || 0;
      const tot = Number(c.total) || (e >= s ? (e - s + 1) : 0);
      const pct = tot > 0 ? Math.min(100, (d * 100) / tot) : 0;
      const rng = e >= s ? `${fmtB(s)} – ${fmtB(e)}` : `${fmtB(s)} – ∞`;
      const spd = Number(c.speed) || 0;
      const share = (spd > 0 && totalSpd > 0) ? ` (${Math.round(spd * 100 / totalSpd)}%)` : '';
      const stCls = String(c.state || 'idle').toLowerCase();
      return `<tr data-cid="${c.id}" title="Click to highlight on Progress map">
        <td class="mono" style="font-weight:700">#${c.id}</td>
        <td><span class="conn-st ${esc(stCls)}">${esc(stCls)}</span></td>
        <td class="mono" style="opacity:.82">${esc(rng)}</td>
        <td class="mono"><span class="conn-mini-bar"><i style="width:${pct.toFixed(1)}%"></i></span>${tot > 0 ? pct.toFixed(0) + '%' : 'stream'}</td>
        <td class="mono" style="color:var(--cya-acc);font-weight:600">${spd > 0 ? esc(fmtSpd(spd) + share) : '—'}</td>
        <td class="mono" style="opacity:.74">${esc(c.host || '—')}${c.retries ? ` · ${c.retries} retry` : ''}</td>
      </tr>`;
    }).join('');
  }

  function renderSmartAlert(j, isMissing){
    const alertEl = $('#drAlert');
    if(!alertEl) return;
    if(isMissing){
      alertEl.className = 'err-diag-box warn';
      alertEl.style.display = 'flex';
      alertEl.innerHTML = `
        <div class="err-diag-top">
          <span class="err-diag-title"><svg class="i"><use href="#i-warn"/></svg>File Missing on Disk</span>
          <button class="glass c-amber tb-btn" style="height:26px;font-size:11px;padding:0 10px" data-diag-act="retry" type="button">Re-download</button>
        </div>
        <div class="err-diag-exp">This completed file was moved or deleted outside OpenDL.</div>`;
      return;
    }
    if(j.status === 'failed' && j.error){
      const diag = j.error_info || {
        title: 'Transfer Failed',
        explanation: j.error,
        next_step: 'Retry the transfer or update the URL.',
        action: 'retry',
        action_label: 'Retry',
      };
      alertEl.className = 'err-diag-box';
      alertEl.style.display = 'flex';
      alertEl.innerHTML = `
        <div class="err-diag-top">
          <span class="err-diag-title"><svg class="i"><use href="#i-error-circle"/></svg>${esc(diag.title)}</span>
          <div style="display:flex;gap:5px">
            ${diag.action === 'update_url' ? `<button class="glass c-cyan tb-btn" style="height:26px;font-size:11px;padding:0 10px" data-diag-act="update_url" type="button">Update Link</button>` : ''}
            ${diag.action === 'check_proxy' || diag.action === 'check_tls' ? `<button class="glass c-indigo tb-btn" style="height:26px;font-size:11px;padding:0 10px" data-diag-act="open_settings" type="button">${esc(diag.action_label || 'Settings')}</button>` : ''}
            <button class="glass c-surface tb-btn" style="height:26px;font-size:11px;padding:0 10px" data-diag-act="retry" type="button">Retry</button>
          </div>
        </div>
        <div class="err-diag-exp">${esc(diag.explanation)}</div>
        <div class="err-diag-next"><strong>Next step:</strong> ${esc(diag.next_step)}</div>`;
      return;
    }
    alertEl.style.display = 'none';
  }

  function onThemeChange(){ if(blockMap) blockMap.refreshPalette(); }
  function onResize(){ if(blockMap) blockMap.resize(); }

  window.OpenDLDock = {
    init,
    renderProgressTab,
    renderConnectionsTab,
    renderSmartAlert,
    onThemeChange,
    onResize,
    syncProgView,
    resetHighlight(){ highlightConnId = null; if(blockMap) blockMap.setHighlightConn(null); },
  };
})();
