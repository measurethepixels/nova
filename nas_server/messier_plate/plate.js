(() => {
  const D = JSON.parse(document.getElementById('data').textContent);
  const FRAME = 76, FRAME_S = 43;   // S50 frame, arcmin (1920 × 1080 px at 2.37″/px)
  const GROUPS = [
    { id: 'GX', label: 'Galaxies', types: ['GX'] },
    { id: 'GC', label: 'Globulars', types: ['GC'] },
    { id: 'OC', label: 'Open clusters', types: ['OC', 'SC', 'AS', 'DS'] },
    { id: 'NB', label: 'Nebulae', types: ['EN', 'RN', 'PN', 'SN'] },
  ];
  const SYM = {
    GX: '<svg viewBox="0 0 24 24"><ellipse cx="12" cy="12" rx="10" ry="4.2" transform="rotate(-28 12 12)" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/></svg>',
    GC: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 3v18M3 12h18" stroke="currentColor" stroke-width="1.2"/></svg>',
    OC: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="2.4 2.4"/></svg>',
    NB: '<svg viewBox="0 0 24 24"><rect x="3.5" y="3.5" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6"/></svg>',
    PN: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 2v5M12 17v5M2 12h5M17 12h5" stroke="currentColor" stroke-width="1.6"/></svg>',
  };
  const groupOf = t => GROUPS.find(g => g.types.includes(t)).id;
  const symOf = t => t === 'PN' ? SYM.PN : SYM[groupOf(t)];
  const fmtRA = d => { const h = d / 15, hh = Math.floor(h), mm = Math.round((h - hh) * 60); return `${String(hh).padStart(2, '0')}h ${String(mm % 60).padStart(2, '0')}m`; };
  const fmtDec = d => `${d < 0 ? '−' : '+'}${Math.abs(d).toFixed(1)}°`;
  const fit = s => s > FRAME ? ['mosaic', `At ${s}′ it is wider than one Seestar frame (${FRAME}′ × ${FRAME_S}′). Plan a mosaic.`]
                 : s > FRAME_S ? ['tight', `At ${s}′ it fits the long side of one frame (${FRAME}′) but not the short side (${FRAME_S}′). Rotate the framing.`]
                 : s < 3 ? ['small', `At ${s}′ it spans only about ${Math.max(1, Math.round(s * 60 / 2.37))} pixels across. Small for the S50.`]
                 : ['fits', `At ${s}′ it fits comfortably in one Seestar frame.`];

  const state = { view: 'plate', st: 'all', groups: new Set(GROUPS.map(g => g.id)), sel: 31 };
  let processed = 0;
  const byN = new Map(D.map(o => [o.n, o]));

  // barcode
  const bc = document.getElementById('barcode');
  D.forEach(o => {
    const i = document.createElement('i');
    if (o.status === 'processed') { processed++; i.className = o.via ? 'v' : 'p'; }
    i.title = `M ${o.n}`; i.addEventListener('click', () => select(o.n, true));
    bc.append(i);
  });
  document.getElementById('cnt').innerHTML = `${processed}<small> / 110</small>`;

  // chips
  const chips = document.getElementById('chips');
  GROUPS.forEach(g => {
    const all = D.filter(o => g.types.includes(o.type)), done = all.filter(o => o.status === 'processed').length;
    const b = document.createElement('button');
    b.className = 'chip'; b.setAttribute('aria-pressed', 'true');
    b.innerHTML = `${SYM[g.id]}${g.label} <b>${done}/${all.length}</b>`;
    b.addEventListener('click', () => {
      if (state.groups.has(g.id) && state.groups.size === GROUPS.length) { state.groups = new Set([g.id]); }
      else if (state.groups.has(g.id)) { state.groups.delete(g.id); if (!state.groups.size) state.groups = new Set(GROUPS.map(x => x.id)); }
      else state.groups.add(g.id);
      [...chips.children].forEach((c, k) => c.setAttribute('aria-pressed', String(state.groups.has(GROUPS[k].id))));
      applyFilter();
    });
    chips.append(b);
  });

  // plate
  const plate = document.getElementById('plate');
  const cells = new Map();
  D.forEach(o => {
    const c = document.createElement('button');
    c.className = 'cell ' + (o.status === 'processed' ? 'p' : 'none');
    c.setAttribute('aria-label', `M ${o.n}${o.name ? ', ' + o.name : ''}, ${o.typeLabel}, ${o.status === 'processed' ? 'processed' : 'not processed yet'}`);
    c.tabIndex = o.n === state.sel ? 0 : -1;
    const k = o.size / FRAME;
    let h = '';
    if (o.img) h += `<img src="${o.img}" alt="" loading="lazy" decoding="async">`;
    else h += `<span class="ghost" style="width:${Math.max(6, Math.min(k, 3) * 100)}%;height:${Math.max(6, Math.min(k, 3) * 100)}%"></span><span class="sym">${symOf(o.type)}</span>`;
    const big = tierOf(o) > 1;
    h += `<span class="no${big ? ' big' : ''}">M${o.n}</span>`;
    if (big && o.name) h += `<span class="nm">${o.name}</span>`;
    if (o.via) h += `<span class="via">via ${o.via.replace(' ', ' ')}</span>`;
    else if (o.score != null) h += `<span class="sc">${o.score.toFixed(1)}</span>`;
    h += `<span class="size${k > 1 ? ' over' : ''}" style="width:${Math.min(k, 1) * 100}%"></span>`;
    c.innerHTML = h;
    c.addEventListener('click', () => select(o.n, true));
    c.addEventListener('mouseenter', () => { if (matchMedia('(hover: hover)').matches) select(o.n, false); });
    c.addEventListener('keydown', ev => {
      // tiles have mixed sizes, so arrows walk the catalogue sequence
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[ev.key];
      if (ev.key === 'Home') { ev.preventDefault(); select(1, true, true); }
      else if (ev.key === 'End') { ev.preventDefault(); select(110, true, true); }
      else if (step) { ev.preventDefault(); const n = o.n + step; if (n >= 1 && n <= 110) select(n, true, true); }
    });
    cells.set(o.n, c); plate.append(c);
  });

  // In-order packer. Tiles are placed strictly M 1 → M 110: each goes to the first free spot at or after the
  // previous tile in reading order (never earlier, which is what CSS `dense` did). The holes this leaves at row
  // ends become plate-note tiles carrying real facts, so the plate is full without reordering anything.
  // the 19 classic showpieces get double squares. Only column counts that leave few gaps are used
  // (searched over 3-18: 4→5, 6→7, 8→9, 12→1, 16→9 note tiles; 9, 10, 13, 14 leave 13-15).
  function tierOf(o) { return o.show ? 2 : 1; }
  const NOTES = (() => {
    const count = ids => { const a = D.filter(o => ids.includes(o.type)); return `${a.filter(o => o.status === 'processed').length}/${a.length}`; };
    return [
      ['76′', 'one Seestar frame across'],
      [count(['GX']), 'galaxies processed'],
      [count(['GC']), 'globular clusters'],
      [count(['OC', 'SC', 'AS', 'DS']), 'open clusters & star fields'],
      [count(['EN', 'RN', 'PN', 'SN']), 'nebulae & remnants'],
      [String(D.filter(o => o.size > FRAME).length), 'need a mosaic'],
      ['2.37″', 'per pixel, native'],
      [String(D.filter(o => o.via).length), 'tiles cut from a neighbour'],
      [String(D.filter(o => o.size < 3).length), 'smaller than 3′'],
    ];
  })();
  let lastCols = 0;
  function pack() {
    const w = plate.clientWidth || plate.parentElement.clientWidth;
    const cols = [4, 6, 8, 12, 16].reduce((a, b) => Math.abs(w / b - 80) < Math.abs(w / a - 80) ? b : a);
    const cellPx = (w - 3 * (cols - 1)) / cols;
    plate.style.setProperty('--cols', cols); plate.style.setProperty('--cell', cellPx + 'px');
    if (cols === lastCols) return;
    lastCols = cols;
    plate.querySelectorAll('.note').forEach(n => n.remove());
    const occ = new Set(), key = (r, c) => r * 64 + c;
    const free = (r, c, s) => { if (c + s > cols) return false; for (let i = 0; i < s; i++) for (let j = 0; j < s; j++) if (occ.has(key(r + i, c + j))) return false; return true; };
    let r = 0, c = 0, rows = 0;
    D.forEach(o => {
      const s = tierOf(o);
      while (!free(r, c, s)) { c++; if (c >= cols) { c = 0; r++; } }
      for (let i = 0; i < s; i++) for (let j = 0; j < s; j++) occ.add(key(r + i, c + j));
      const el = cells.get(o.n);
      el.style.gridArea = `${r + 1} / ${c + 1} / span ${s} / span ${s}`;
      el.classList.toggle('t3', s === 3); el.classList.toggle('t2', s === 2);
      rows = Math.max(rows, r + s);
      c += s; if (c >= cols) { c = 0; r++; }
    });
    let k = 0;
    for (let i = 0; i < rows; i++) for (let j = 0; j < cols; j++) if (!occ.has(key(i, j))) {
      const [b, t] = NOTES[k++ % NOTES.length];
      const n = document.createElement('div'); n.className = 'note'; n.setAttribute('aria-hidden', 'true');
      n.style.gridArea = `${i + 1} / ${j + 1}`; n.innerHTML = `<b>${b}</b><span>${t}</span>`; plate.append(n);
    }
  }
  pack();
  new ResizeObserver(() => requestAnimationFrame(pack)).observe(plate.parentElement);
  addEventListener('orientationchange', () => setTimeout(pack, 120));

  // sky chart: equirectangular, RA 24h (left) → 0h (right), Dec −40° … +75°
  const svg = document.getElementById('sky'), NS = 'http://www.w3.org/2000/svg';
  const W = 1200, H = 560, L = 48, R = 18, T = 18, B = 34, decMin = -40, decMax = 75;
  const X = ra => L + (1 - ra / 360) * (W - L - R), Y = dec => T + (decMax - dec) / (decMax - decMin) * (H - T - B);
  const el = (n, a, p = svg) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); p.append(e); return e; };
  for (let h = 0; h <= 24; h += 2) { el('line', { x1: X(h * 15), x2: X(h * 15), y1: T, y2: H - B, class: 'grid' }); if (h < 24) el('text', { x: X(h * 15), y: H - 12, 'text-anchor': 'middle' }).textContent = `${h}h`; }
  for (let d = -30; d <= 75; d += 15) { el('line', { x1: L, x2: W - R, y1: Y(d), y2: Y(d), class: 'grid' + (d === 0 ? ' eq' : '') }); el('text', { x: L - 8, y: Y(d) + 4, 'text-anchor': 'end' }).textContent = `${d > 0 ? '+' : ''}${d}°`; }
  const defs = el('defs', {});
  const dots = new Map();
  [...D].sort((a, b) => b.size - a.size).forEach(o => {
    const r = Math.max(4.5, Math.min(26, 3 + Math.sqrt(o.size) * 1.7));
    const g = el('g', { class: 'obj' + (o.status === 'processed' ? ' p' : ''), tabindex: '-1' });
    g.append(Object.assign(document.createElementNS(NS, 'title'), { textContent: `M ${o.n}${o.name ? ' — ' + o.name : ''}` }));
    if (o.img) {
      const cp = el('clipPath', { id: `c${o.n}` }, defs); el('circle', { cx: X(o.ra), cy: Y(o.dec), r }, cp);
      el('circle', { class: 'r', cx: X(o.ra), cy: Y(o.dec), r }, g);
      el('image', { href: o.img, x: X(o.ra) - r, y: Y(o.dec) - r, width: 2 * r, height: 2 * r, 'clip-path': `url(#c${o.n})`, preserveAspectRatio: 'xMidYMid slice' }, g);
      el('circle', { class: 'r', cx: X(o.ra), cy: Y(o.dec), r, fill: 'none' }, g).style.fill = 'none';
    } else el('circle', { class: 'r', cx: X(o.ra), cy: Y(o.dec), r }, g);
    el('text', { x: X(o.ra), y: Y(o.dec) + r + 10, 'text-anchor': 'middle' }, g).textContent = o.n;
    g.addEventListener('click', () => select(o.n, true));
    dots.set(o.n, g);
  });

  // panel
  const panel = document.getElementById('panel'), scrim = document.getElementById('scrim');
  const phone = () => matchMedia('(max-width: 760px), (max-height: 540px)').matches;
  function render(o) {
    const well = document.getElementById('well');
    const k = o.size / FRAME;
    well.innerHTML = o.img
      ? `<img src="${o.img}" alt="M ${o.n}${o.name ? ', ' + o.name : ''}, NOVA processed tile">`
      : `<span class="frame"></span><span class="ghost" style="width:${Math.max(3, Math.min(k, 1.6) * 100)}%;aspect-ratio:1"></span><span class="wlabel">S50 frame · ${FRAME}′ × ${FRAME_S}′</span>`;
    document.getElementById('pName').innerHTML = `M ${o.n}<span>${o.name || o.typeLabel}</span>`;
    const st = document.getElementById('pStatus');
    st.className = 'status ' + (o.status === 'processed' ? (o.via ? 'v' : 'p') : '');
    st.querySelector('span').textContent = o.status === 'processed' ? (o.via ? `Tile from the ${o.via} field` : 'Processed by NOVA') : 'Not processed yet';
    const facts = [['Type', o.typeLabel], ['Size', `${o.size}′`], ['Magnitude', o.mag.toFixed(1)], ['Position', `${fmtRA(o.ra)} · ${fmtDec(o.dec)}`]];
    if (o.score != null) facts.push(['NOVA score', `${o.score.toFixed(1)} / 10`]);
    document.getElementById('pFacts').innerHTML = facts.map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join('');
    const [kind, txt] = fit(o.size);
    document.getElementById('pVerdict').innerHTML = `<b>${{ mosaic: 'Mosaic target', tight: 'Tight framing', small: 'Small target', fits: 'One frame' }[kind]}.</b> ${txt}`;
    const f = document.getElementById('pFolio');
    f.innerHTML = o.status === 'processed' || o.folio ? `<a href="/folio/${encodeURIComponent(o.via || 'M ' + o.n)}">Open the ${o.via ? o.via + ' ' : ''}folio →</a>` : 'No folio yet';
  }
  function select(n, pin, focus) {
    const prev = state.sel; state.sel = n;
    cells.get(prev)?.classList.remove('sel'); cells.get(prev) && (cells.get(prev).tabIndex = -1);
    dots.get(prev)?.classList.remove('sel'); bc.children[prev - 1]?.classList.remove('sel');
    const c = cells.get(n); c.classList.add('sel'); c.tabIndex = 0; if (focus) c.focus();
    dots.get(n).classList.add('sel'); dots.get(n).parentNode.append(dots.get(n)); bc.children[n - 1].classList.add('sel');
    render(byN.get(n));
    if (pin && phone()) { panel.classList.add('open'); scrim.classList.add('open'); }
  }
  const closeSheet = () => { panel.classList.remove('open'); scrim.classList.remove('open'); };
  document.getElementById('close').addEventListener('click', closeSheet);
  scrim.addEventListener('click', closeSheet);
  document.getElementById('prev').addEventListener('click', () => select(state.sel > 1 ? state.sel - 1 : 110, false));
  document.getElementById('next').addEventListener('click', () => select(state.sel < 110 ? state.sel + 1 : 1, false));
  addEventListener('keydown', e => { if (e.key === 'Escape') closeSheet(); });

  // filters + view
  function applyFilter() {
    D.forEach(o => {
      const on = state.groups.has(groupOf(o.type)) && (state.st === 'all' || (state.st === 'p') === (o.status === 'processed'));
      cells.get(o.n).classList.toggle('dim', !on); dots.get(o.n).classList.toggle('dim', !on);
    });
  }
  document.querySelectorAll('[data-st]').forEach(b => b.addEventListener('click', () => {
    state.st = b.dataset.st; document.querySelectorAll('[data-st]').forEach(x => x.setAttribute('aria-pressed', String(x === b))); applyFilter();
  }));
  const setView = v => {
    state.view = v; document.getElementById('vPlate').setAttribute('aria-pressed', String(v === 'plate')); document.getElementById('vSky').setAttribute('aria-pressed', String(v === 'sky'));
    plate.hidden = v !== 'plate'; document.getElementById('skyBox').hidden = v !== 'sky';
    try { localStorage.setItem('mplate-view', v); } catch (e) {}
  };
  document.getElementById('vPlate').addEventListener('click', () => setView('plate'));
  document.getElementById('vSky').addEventListener('click', () => setView('sky'));
  try { const v = localStorage.getItem('mplate-view'); if (v === 'sky') setView('sky'); } catch (e) {}

  select(state.sel, false);
})();
