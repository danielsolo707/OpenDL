/* High-Density FDM-Style Sea Glass Canvas 2D Progress Block Map */
(function(){
  'use strict';

  const PENDING = 0, PREALLOC = 1, PARTIAL = 2, ACTIVE = 3, DONE = 4, RETRYING = 5;
  const STREAM_UNITS = [
    65536, 131072, 262144, 524288, 1048576, 2097152, 4194304,
    8388608, 16777216, 33554432, 67108864, 134217728
  ];

  function fmtB(n){
    n = Number(n) || 0;
    if(n < 1024) return n + ' B';
    const u = ['KB','MB','GB','TB'];
    let i = -1;
    do { n /= 1024; i++; } while(n >= 1024 && i < u.length - 1);
    return (n >= 100 ? n.toFixed(0) : n >= 10 ? n.toFixed(1) : n.toFixed(2)) + ' ' + u[i];
  }

  function mergeIntervals(ivs){
    if(!ivs.length) return [];
    ivs.sort((a, b) => a[0] - b[0]);
    const out = [ivs[0].slice()];
    for(let i = 1; i < ivs.length; i++){
      const cur = ivs[i], last = out[out.length - 1];
      if(cur[0] <= last[1] + 1){
        if(cur[1] > last[1]) last[1] = cur[1];
      } else {
        out.push(cur.slice());
      }
    }
    return out;
  }

  function decodeBitfield(hex, totalPieces){
    const raw = String(hex || '').trim();
    if(!raw) return null;
    const padded = (raw.length % 2 === 1) ? (raw + '0') : raw;
    const bits = [];
    for(let i = 0; i < padded.length; i += 2){
      const b = parseInt(padded.slice(i, i + 2), 16);
      if(Number.isNaN(b)) return null;
      for(let s = 7; s >= 0; s--) bits.push((b >> s) & 1);
    }
    return (totalPieces > 0 && bits.length > totalPieces) ? bits.slice(0, totalPieces) : bits;
  }

  function computeMap(job, transfer, numBlocks){
    const n = Math.max(1, Math.min(2400, numBlocks | 0));
    const st = String((job && job.status) || '').toLowerCase();
    const t = transfer || {};
    const total = Math.max(0, Number(t.total || (job && job.total) || 0));
    const downloaded = Math.max(0, Number(t.downloaded || (job && job.downloaded) || 0));
    const alloc = Math.max(0, Number(t.allocated_bytes || 0));
    const mode = String(t.mode || (total > 0 ? 'single' : 'stream_unknown'));
    const spans = Array.isArray(t.spans) ? t.spans : [];

    if(st === 'completed'){
      return {
        blocks: new Uint8Array(n).fill(DONE),
        fills: new Float32Array(n).fill(1),
        blockSize: (total || downloaded) > 0 ? Math.max(1, Math.floor((total || downloaded) / n)) : 0,
        doneBlocks: n, totalBlocks: n, streaming: false, total: total || downloaded
      };
    }

    if(t.bitfield){
      const bits = decodeBitfield(t.bitfield, Number(t.bitfield_pieces) || 0);
      if(bits && bits.length){
        const blocks = new Uint8Array(n);
        const fills = new Float32Array(n);
        let doneBlocks = 0;
        const pc = bits.length;
        for(let i = 0; i < n; i++){
          const p0 = Math.floor((i * pc) / n);
          const p1 = Math.min(pc, Math.max(p0 + 1, Math.floor(((i + 1) * pc) / n)));
          let ones = 0;
          for(let p = p0; p < p1; p++) ones += bits[p];
          const cnt = Math.max(1, p1 - p0);
          fills[i] = ones / cnt;
          if(ones >= cnt){ blocks[i] = DONE; doneBlocks++; }
          else if(ones > 0){ blocks[i] = PARTIAL; }
          else { blocks[i] = PENDING; }
        }
        return {
          blocks, fills,
          blockSize: total > 0 ? Math.max(1, Math.floor(total / n)) : 0,
          doneBlocks, totalBlocks: n, streaming: false, total
        };
      }
    }

    // Unknown-size streaming mode
    if(total <= 0){
      let unit = STREAM_UNITS[0];
      const cap = Math.max(1, Math.floor(n * 0.80));
      for(let i = 0; i < STREAM_UNITS.length; i++){
        unit = STREAM_UNITS[i];
        if(downloaded <= unit * cap) break;
      }
      while(downloaded > unit * cap) unit *= 2;
      const full = downloaded > 0 ? Math.min(n - 1, Math.floor(downloaded / unit)) : 0;
      const rem = downloaded > 0 ? Math.max(0, downloaded - full * unit) : 0;
      const blocks = new Uint8Array(n);
      const fills = new Float32Array(n);
      for(let i = 0; i < full; i++){ blocks[i] = DONE; fills[i] = 1; }
      const live = st === 'active';
      if(full < n && (downloaded > 0 || live)){
        blocks[full] = live ? ACTIVE : (rem > 0 ? PARTIAL : PENDING);
        fills[full] = Math.max(live ? 0.25 : 0, Math.min(1, rem / unit));
      }
      return {
        blocks, fills, blockSize: unit, doneBlocks: full, totalBlocks: n,
        streaming: true, total: unit * n
      };
    }

    // Known-size exact byte projection
    const rawIvs = [];
    const actBlocks = new Set();
    const retBlocks = new Set();
    for(const sp of spans){
      if(!Array.isArray(sp) || sp.length < 3) continue;
      const s = Math.max(0, Number(sp[0]) || 0);
      let d = Math.max(0, Number(sp[1]) || 0);
      let e = Number(sp[2]);
      if(e < 0 || e >= total) e = total - 1;
      if(s >= total) continue;
      const want = Math.max(0, e - s + 1);
      d = Math.min(d, want);
      if(d > 0) rawIvs.push([s, s + d - 1]);
      if(sp.length >= 4 && d < want){
        const spSt = String(sp[3] || '').toLowerCase();
        const cur = Math.min(total - 1, s + d);
        const bi = Math.min(n - 1, Math.floor((cur * n) / total));
        if(spSt === 'retrying') retBlocks.add(bi);
        else if(spSt === 'downloading' || spSt === 'active' || spSt === 'connecting') actBlocks.add(bi);
      }
    }
    if(!rawIvs.length && downloaded > 0){
      rawIvs.push([0, Math.min(downloaded, total) - 1]);
    }
    const merged = mergeIntervals(rawIvs);
    const blocks = new Uint8Array(n);
    const fills = new Float32Array(n);
    let doneBlocks = 0;
    let mi = 0;
    for(let i = 0; i < n; i++){
      const bStart = Math.floor((i * total) / n);
      let bEnd = Math.floor(((i + 1) * total) / n) - 1;
      if(bEnd < bStart) bEnd = bStart;
      if(bEnd >= total) bEnd = total - 1;
      const bLen = bEnd - bStart + 1;
      while(mi < merged.length && merged[mi][1] < bStart) mi++;
      let cov = 0;
      for(let j = mi; j < merged.length && merged[j][0] <= bEnd; j++){
        const ovS = Math.max(bStart, merged[j][0]);
        const ovE = Math.min(bEnd, merged[j][1]);
        if(ovE >= ovS) cov += (ovE - ovS + 1);
        if(merged[j][1] > bEnd) break;
      }
      const ratio = Math.min(1, cov / Math.max(1, bLen));
      fills[i] = ratio;
      if(cov >= bLen){ blocks[i] = DONE; doneBlocks++; }
      else if(retBlocks.has(i)){ blocks[i] = RETRYING; }
      else if(actBlocks.has(i)){ blocks[i] = ACTIVE; }
      else if(cov > 0){ blocks[i] = PARTIAL; }
      else if(alloc > 0 && alloc < total && bStart < alloc){ blocks[i] = PREALLOC; }
      else { blocks[i] = PENDING; }
    }
    return {
      blocks, fills, blockSize: Math.max(1, Math.floor(total / n)),
      doneBlocks, totalBlocks: n, streaming: false, total
    };
  }

  function hexToRgb(hex){
    const s = String(hex || '').trim();
    if(s.startsWith('rgb')){
      const m = s.match(/(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/);
      return m ? [+m[1], +m[2], +m[3]] : [56, 232, 223];
    }
    const h = s.replace('#', '');
    if(h.length === 3){
      return [parseInt(h[0]+h[0],16), parseInt(h[1]+h[1],16), parseInt(h[2]+h[2],16)];
    }
    if(h.length >= 6){
      return [parseInt(h.slice(0,2),16), parseInt(h.slice(2,4),16), parseInt(h.slice(4,6),16)];
    }
    return [56, 232, 223];
  }
  function rgba(rgb, a){ return `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${a.toFixed(3)})`; }

  class SeaGlassBlockMap {
    constructor(canvas, tooltipEl){
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.tooltip = tooltipEl;
      this.job = null;
      this.transfer = null;
      this.highlightConnId = null;
      this.map = null;
      this.cols = 64;
      this.rows = 12;
      this.cell = 7;
      this.gap = 2.5;
      this.padX = 10;
      this.padY = 8;
      this.hoverIdx = -1;
      this.rafId = null;
      this.palette = null;
      this._bindEvents();
      this.refreshPalette();
    }

    refreshPalette(){
      const cs = getComputedStyle(document.body);
      const isLight = document.body.classList.contains('theme-light');
      const cya = hexToRgb(cs.getPropertyValue('--cya-acc') || '#38e8df');
      const ind = hexToRgb(cs.getPropertyValue('--ind-acc') || '#8a9bff');
      const eme = hexToRgb(cs.getPropertyValue('--eme-acc') || '#34d399');
      const amb = hexToRgb(cs.getPropertyValue('--amb-acc') || '#fbbf24');
      const cor = hexToRgb(cs.getPropertyValue('--cor-acc') || '#fb7185');
      this.palette = { isLight, cya, ind, eme, amb, cor };
      this.draw(performance.now());
    }

    _bindEvents(){
      if(typeof ResizeObserver !== 'undefined' && this.canvas.parentElement){
        this._ro = new ResizeObserver(() => this.resize());
        this._ro.observe(this.canvas.parentElement);
      }
      this.canvas.addEventListener('mousemove', e => this._onMove(e));
      this.canvas.addEventListener('mouseleave', () => {
        this.hoverIdx = -1;
        if(this.tooltip) this.tooltip.style.display = 'none';
        this.draw(performance.now());
      });
    }

    resize(){
      const host = this.canvas.parentElement;
      if(!host) return;
      const w = host.clientWidth;
      const h = host.clientHeight;
      if(w < 20 || h < 20) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this._cssW = w;
      this._cssH = h;

      // Target crisp FDM-density Sea Glass cells (~6.5-8px squares, ~800-1600 blocks on desktop)
      const targetPitch = w >= 900 ? 9.5 : (w >= 560 ? 10.0 : 11.0);
      this.padX = 10;
      this.padY = 8;
      const usableW = Math.max(40, w - this.padX * 2);
      const usableH = Math.max(32, h - this.padY * 2);
      this.cols = Math.max(16, Math.min(140, Math.floor(usableW / targetPitch)));
      this.rows = Math.max(4, Math.min(22, Math.floor(usableH / targetPitch)));
      // Cap total cells cleanly to <= 1800 so every square stays sharp and legible
      while(this.cols * this.rows > 1800 && this.rows > 6) this.rows--;
      const pitchX = usableW / this.cols;
      const pitchY = usableH / this.rows;
      const pitch = Math.min(pitchX, pitchY);
      this.gap = Math.max(1.8, Math.min(2.8, pitch * 0.26));
      this.cell = Math.max(3.5, pitch - this.gap);
      this.pitchX = pitchX;
      this.pitchY = pitchY;
      // Symmetrically center grid inside stage so left/right and top/bottom rims match
      const drawnW = this.cols * this.pitchX - this.gap;
      const drawnH = this.rows * this.pitchY - this.gap;
      this.padX = Math.max(6, (w - drawnW) / 2);
      this.padY = Math.max(6, (h - drawnH) / 2);

      this._recompute();
      this.draw(performance.now());
    }

    update(job, transfer){
      this.job = job;
      this.transfer = transfer;
      if(!this._cssW || !this._cssH) this.resize();
      else this._recompute();
      this.draw(performance.now());
      this._syncLoop();
    }

    setHighlightConn(connId){
      this.highlightConnId = connId;
      this.draw(performance.now());
    }

    _recompute(){
      if(!this.job) return;
      this.map = computeMap(this.job, this.transfer, this.cols * this.rows);
    }

    _shouldAnimate(){
      if(!this.job || this.job.status !== 'active') return false;
      if(document.hidden) return false;
      const dock = document.getElementById('bottomDock');
      const pane = document.getElementById('dockProgPane');
      return Boolean(dock && dock.classList.contains('open') && !dock.classList.contains('minimized') && pane && pane.classList.contains('active'));
    }

    _syncLoop(){
      if(this._shouldAnimate()){
        if(this.rafId === null){
          const tick = (ts) => {
            if(!this._shouldAnimate()){ this.rafId = null; return; }
            this.draw(ts);
            this.rafId = requestAnimationFrame(tick);
          };
          this.rafId = requestAnimationFrame(tick);
        }
      } else if(this.rafId !== null){
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      }
    }

    _highlightRange(){
      if(!this.highlightConnId || !this.transfer || !Array.isArray(this.transfer.connections)) return null;
      const c = this.transfer.connections.find(x => x.id === this.highlightConnId);
      if(!c) return null;
      return [Number(c.start) || 0, Number(c.end) >= 0 ? Number(c.end) : (this.map ? this.map.total : 0)];
    }

    draw(ts){
      const ctx = this.ctx;
      const w = this._cssW, h = this._cssH;
      if(!ctx || !w || !h || !this.map || !this.palette) return;
      ctx.clearRect(0, 0, w, h);

      const { isLight, cya, ind, eme, amb, cor } = this.palette;
      const { blocks, fills, totalBlocks, total } = this.map;
      const pulse = 0.5 + 0.5 * Math.sin((ts || 0) * 0.0065);
      const hlRange = this._highlightRange();
      const cw = Math.max(3, this.pitchX - this.gap);
      const ch = Math.max(3, this.pitchY - this.gap);
      const r = Math.min(2.4, cw * 0.28, ch * 0.28);

      const pendFill = isLight ? 'rgba(20,34,64,0.085)' : 'rgba(255,255,255,0.068)';
      const pendStroke = isLight ? 'rgba(20,34,64,0.11)' : 'rgba(255,255,255,0.05)';
      const preFill = rgba(ind, isLight ? 0.16 : 0.17);
      const doneFill = rgba(cya, isLight ? 0.86 : 0.82);
      const doneEme = rgba(eme, isLight ? 0.88 : 0.84);
      const specLine = isLight ? 'rgba(255,255,255,0.48)' : 'rgba(255,255,255,0.28)';
      const isDoneJob = this.job && this.job.status === 'completed';

      for(let i = 0; i < totalBlocks; i++){
        const col = i % this.cols;
        const row = (i / this.cols) | 0;
        const x = this.padX + col * this.pitchX;
        const y = this.padY + row * this.pitchY;
        const st = blocks[i];

        let dimmed = false;
        let highlighted = false;
        if(hlRange && total > 0){
          const bStart = (i * total) / totalBlocks;
          const bEnd = ((i + 1) * total) / totalBlocks;
          if(bEnd >= hlRange[0] && bStart <= hlRange[1]) highlighted = true;
          else dimmed = true;
        }

        ctx.save();
        if(dimmed) ctx.globalAlpha = 0.28;

        ctx.beginPath();
        if(ctx.roundRect) ctx.roundRect(x, y, cw, ch, r);
        else ctx.rect(x, y, cw, ch);

        if(st === DONE){
          ctx.fillStyle = isDoneJob ? doneEme : doneFill;
          ctx.fill();
          // Sea Glass specular top gleam
          ctx.fillStyle = specLine;
          ctx.fillRect(x + 1, y + 0.5, Math.max(1, cw - 2), 1);
        } else if(st === ACTIVE){
          const a = 0.62 + 0.36 * pulse;
          ctx.fillStyle = rgba(cya, a);
          ctx.shadowColor = rgba(cya, 0.72);
          ctx.shadowBlur = 4 + 4 * pulse;
          ctx.fill();
          ctx.shadowBlur = 0;
          ctx.fillStyle = 'rgba(255,255,255,0.62)';
          ctx.fillRect(x + 1, y + 0.5, Math.max(1, cw - 2), 1.2);
        } else if(st === PARTIAL){
          const f = Math.max(0.22, fills[i] || 0.35);
          ctx.fillStyle = rgba(ind, 0.25 + 0.45 * f);
          ctx.fill();
          // inner proportional fill accent
          ctx.fillStyle = rgba(cya, 0.45 + 0.35 * f);
          ctx.fillRect(x, y + ch * (1 - f), cw, Math.max(1.5, ch * f));
        } else if(st === RETRYING){
          ctx.fillStyle = rgba(cor, 0.55 + 0.32 * pulse);
          ctx.fill();
        } else if(st === PREALLOC){
          ctx.fillStyle = preFill;
          ctx.fill();
        } else {
          ctx.fillStyle = pendFill;
          ctx.fill();
          ctx.strokeStyle = pendStroke;
          ctx.lineWidth = 0.6;
          ctx.stroke();
        }

        if(highlighted || i === this.hoverIdx){
          ctx.strokeStyle = i === this.hoverIdx ? '#ffffff' : rgba(amb, 0.92);
          ctx.lineWidth = i === this.hoverIdx ? 1.4 : 1.1;
          ctx.stroke();
        }
        ctx.restore();
      }
    }

    _onMove(e){
      if(!this.map || !this.tooltip) return;
      const rect = this.canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const col = Math.floor((mx - this.padX) / this.pitchX);
      const row = Math.floor((my - this.padY) / this.pitchY);
      if(col < 0 || col >= this.cols || row < 0 || row >= this.rows){
        this.hoverIdx = -1;
        this.tooltip.style.display = 'none';
        return;
      }
      const idx = row * this.cols + col;
      if(idx < 0 || idx >= this.map.totalBlocks){
        this.hoverIdx = -1;
        this.tooltip.style.display = 'none';
        return;
      }
      this.hoverIdx = idx;
      const stNames = ['Pending', 'Preallocated', 'Partial', 'Active Frontier', 'Completed', 'Retrying'];
      const st = this.map.blocks[idx];
      const fillPct = Math.round((this.map.fills[idx] || 0) * 100);
      let rangeTxt = '';
      let connTxt = '';
      if(this.map.streaming){
        const b0 = idx * this.map.blockSize;
        const b1 = b0 + this.map.blockSize;
        rangeTxt = `${fmtB(b0)} – ${fmtB(b1)} (streaming)`;
      } else if(this.map.total > 0){
        const b0 = Math.floor((idx * this.map.total) / this.map.totalBlocks);
        const b1 = Math.floor(((idx + 1) * this.map.total) / this.map.totalBlocks);
        rangeTxt = `${fmtB(b0)} – ${fmtB(b1)}`;
        const conns = (this.transfer && Array.isArray(this.transfer.connections)) ? this.transfer.connections : [];
        const owner = conns.find(c => {
          const ce = Number(c.end) >= 0 ? Number(c.end) : this.map.total;
          return b1 >= (Number(c.start) || 0) && b0 <= ce;
        });
        if(owner){
          const spd = owner.speed > 0 ? ` · ${fmtB(owner.speed)}/s` : '';
          connTxt = `<div class="mono" style="opacity:.82">Conn #${owner.id} (${owner.state})${spd}</div>`;
        }
      }
      this.tooltip.innerHTML =
        `<div class="bm-tt-head">Block #${idx + 1} / ${this.map.totalBlocks} · ${stNames[st] || 'Pending'} (${fillPct}%)</div>` +
        (rangeTxt ? `<div class="mono" style="opacity:.88">${rangeTxt}</div>` : '') +
        connTxt;
      this.tooltip.style.display = 'block';
      const tw = this.tooltip.offsetWidth || 180;
      const th = this.tooltip.offsetHeight || 48;
      const left = Math.max(8, Math.min(rect.width - tw - 8, mx + 12));
      const top = (my - th - 10 >= 6) ? (my - th - 10) : Math.min(rect.height - th - 6, my + 14);
      this.tooltip.style.left = left + 'px';
      this.tooltip.style.top = top + 'px';
      this.draw(performance.now());
    }
  }

  window.OpenDLProgressMap = { SeaGlassBlockMap, computeMap };
})();
