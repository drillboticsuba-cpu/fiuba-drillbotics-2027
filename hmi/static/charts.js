/* Minimal canvas charts for the HMI (no external library: the page must work offline). */
"use strict";

const HMICharts = (() => {
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function setup(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h) return null;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.font = "11px system-ui, sans-serif";
    return { ctx, w, h };
  }

  function niceStep(span, n) {
    const raw = span / Math.max(1, n);
    const p = Math.pow(10, Math.floor(Math.log10(raw)));
    const f = raw / p;
    return (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * p;
  }

  function fmtTime(t) {
    const d = new Date(t);
    return d.toISOString().substring(11, 19);
  }

  const val = (s, r) => (typeof s.fn === "function" ? s.fn(r) : r[s.key]);

  /* Time-series line chart. rows: [{_t: ms, ...}], opts: {t0, t1, series, limits, band, yMin, yMax} */
  function line(canvas, rows, opts) {
    const g = setup(canvas);
    if (!g) return;
    const { ctx, w, h } = g;
    const L = 46, R = 10, T = 8, B = 20;
    const t1 = opts.t1, t0 = opts.t0;
    const vis = rows.filter((r) => r._t >= t0 && r._t <= t1);
    let lo = Infinity, hi = -Infinity;
    for (const s of opts.series) for (const r of vis) {
      const v = val(s, r);
      if (v !== null && v !== undefined && isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    }
    for (const l of opts.limits || []) if (l.y !== null && l.y !== undefined && l.fit !== false) { lo = Math.min(lo, l.y); hi = Math.max(hi, l.y); }
    if (opts.band) { if (opts.band.lo !== null) lo = Math.min(lo, opts.band.lo); if (opts.band.hi !== null) hi = Math.max(hi, opts.band.hi); }
    if (opts.yMin !== undefined) lo = opts.yMin;
    if (opts.yMax !== undefined) hi = Math.max(hi, opts.yMax);
    if (!isFinite(lo) || !isFinite(hi)) { lo = 0; hi = 1; }
    if (hi - lo < 1e-9) { hi += 1; lo -= opts.yMin === undefined ? 1 : 0; }
    const pad = (hi - lo) * 0.08;
    if (opts.yMin === undefined) lo -= pad;
    hi += pad;
    const x = (t) => L + ((t - t0) / (t1 - t0)) * (w - L - R);
    const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (h - T - B);

    // normal operating band (ISA-101: the eye sees a value leave the shade)
    if (opts.band) {
      ctx.fillStyle = css("--normal-band");
      const yb = y(opts.band.hi ?? hi), ya = y(opts.band.lo ?? lo);
      ctx.fillRect(L, Math.min(ya, yb), w - L - R, Math.abs(ya - yb));
    }
    // grid
    ctx.strokeStyle = "#30343e"; ctx.fillStyle = css("--muted"); ctx.lineWidth = 1;
    const step = niceStep(hi - lo, 4);
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      ctx.beginPath(); ctx.moveTo(L, y(v) + 0.5); ctx.lineTo(w - R, y(v) + 0.5); ctx.stroke();
      ctx.textAlign = "right"; ctx.fillText(+v.toFixed(6) + "", L - 4, y(v) + 4);
    }
    const tstep = niceStep((t1 - t0) / 1000, 5) * 1000;
    ctx.textAlign = "center";
    for (let t = Math.ceil(t0 / tstep) * tstep; t <= t1; t += tstep) ctx.fillText(fmtTime(t), x(t), h - 5);
    // limits
    for (const l of opts.limits || []) {
      if (l.y === null || l.y === undefined || l.y < lo || l.y > hi) continue;
      ctx.strokeStyle = l.color || css("--crit"); ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.moveTo(L, y(l.y)); ctx.lineTo(w - R, y(l.y)); ctx.stroke(); ctx.setLineDash([]);
      if (l.label) { ctx.fillStyle = l.color || css("--crit"); ctx.textAlign = "right"; ctx.fillText(l.label, w - R - 2, y(l.y) - 3); }
    }
    // series
    for (const s of opts.series) {
      ctx.strokeStyle = s.color; ctx.lineWidth = s.width || 1.6; ctx.setLineDash(s.dash || []);
      ctx.beginPath();
      let pen = false, last = null;
      for (const r of vis) {
        const v = val(s, r);
        if (v === null || v === undefined || !isFinite(v) || (last && r._t - last > 5000)) { pen = false; }
        if (v === null || v === undefined || !isFinite(v)) { last = r._t; continue; }
        if (pen) ctx.lineTo(x(r._t), y(v)); else ctx.moveTo(x(r._t), y(v));
        pen = true; last = r._t;
      }
      ctx.stroke(); ctx.setLineDash([]);
    }
    // safe-state shading
    if (opts.shadeSafe) {
      ctx.fillStyle = "rgba(255,77,79,0.10)";
      for (const r of vis) if (r.state === "SAFE") ctx.fillRect(x(r._t) - 0.5, T, Math.max(1, (w - L - R) / Math.max(1, vis.length)), h - T - B);
    }
    // legend
    let lx = L + 6;
    ctx.textAlign = "left";
    for (const s of opts.series) {
      if (!s.label) continue;
      ctx.fillStyle = s.color; ctx.fillRect(lx, T + 4, 10, 3);
      ctx.fillStyle = css("--muted"); ctx.fillText(s.label, lx + 14, T + 9);
      lx += ctx.measureText(s.label).width + 30;
    }
    if (!vis.length) { ctx.fillStyle = css("--muted"); ctx.textAlign = "center"; ctx.fillText("waiting for data…", w / 2, h / 2); }
  }

  /* Vertical section: TVD (down) vs horizontal displacement, plan, layers, shoe, bit. */
  function trajectory(canvas, st, cur, surveys, opts = {}) {
    const g = setup(canvas);
    if (!g || !st) return;
    const { ctx, w, h } = g;
    const well = st.well;
    const L = opts.compact ? 34 : 54, R = 12, T = 10, B = opts.compact ? 16 : 26;
    let tvd0 = 0, tvd1 = well.target_tvd * 1.02, vs0 = 0, vs1 = Math.max(...well.plan.map((p) => p.vs)) * 1.08;
    if (opts.compact && cur && cur.tvd_m) {            // zoom around the bit
      tvd0 = Math.max(0, cur.tvd_m - 220); tvd1 = cur.tvd_m + 220;
      vs0 = Math.max(0, (cur.vs_m || 0) - 220); vs1 = (cur.vs_m || 0) + 220;
    }
    // equal scale on both axes so the angles are true
    const sx = (w - L - R) / (vs1 - vs0), sy = (h - T - B) / (tvd1 - tvd0), s = Math.min(sx, sy);
    const x = (v) => L + (v - vs0) * s, y = (d) => T + (d - tvd0) * s;
    // layers
    well.layers.forEach((ly, i) => {
      ctx.fillStyle = i % 2 ? "#262a33" : "#2b303a";
      ctx.fillRect(L, y(ly.top_tvd), w - L - R, (ly.bot_tvd - ly.top_tvd) * s);
      if (!opts.compact) { ctx.fillStyle = css("--muted"); ctx.textAlign = "right"; ctx.fillText(`L${ly.id} ${ly.name}`, w - R - 4, y(ly.top_tvd) + 13); }
    });
    // axes
    ctx.strokeStyle = "#3a3f4b"; ctx.fillStyle = css("--muted"); ctx.textAlign = "right";
    const step = niceStep((tvd1 - tvd0), opts.compact ? 3 : 6);
    for (let d = Math.ceil(tvd0 / step) * step; d <= tvd1; d += step) {
      if (y(d) > h - B) break;
      ctx.beginPath(); ctx.moveTo(L, y(d)); ctx.lineTo(L + 4, y(d)); ctx.stroke(); ctx.fillText(d.toFixed(0), L - 4, y(d) + 4);
    }
    ctx.textAlign = "center";
    const vstep = niceStep(vs1 - vs0, opts.compact ? 2 : 5);
    for (let v = Math.ceil(vs0 / vstep) * vstep; v <= vs1; v += vstep) {
      if (x(v) > w - R) break;
      ctx.fillText(v.toFixed(0), x(v), Math.min(h - 4, y(tvd1) + 14));
    }
    if (!opts.compact) { ctx.save(); ctx.translate(12, h / 2); ctx.rotate(-Math.PI / 2); ctx.fillText("TVD m RKB", 0, 0); ctx.restore(); ctx.fillText("Vertical section m", (L + w) / 2, h - 2); }
    // casing to the shoe
    ctx.strokeStyle = "#9aa3b4"; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.moveTo(x(0) - 3, y(Math.max(0, tvd0))); ctx.lineTo(x(0) - 3, y(well.shoe_tvd)); ctx.stroke();
    ctx.fillStyle = "#9aa3b4"; ctx.beginPath(); ctx.moveTo(x(0) - 3, y(well.shoe_tvd)); ctx.lineTo(x(0) - 10, y(well.shoe_tvd));
    ctx.lineTo(x(0) - 3, y(well.shoe_tvd) - 7); ctx.fill();
    if (!opts.compact) { ctx.textAlign = "left"; ctx.fillText(`shoe ${well.shoe_tvd} m`, x(0) + 8, y(well.shoe_tvd) - 6); }   // right of the casing: clear of the axis labels
    // plan
    ctx.strokeStyle = css("--series-2"); ctx.lineWidth = 1.5; ctx.setLineDash([6, 4]);
    ctx.beginPath(); well.plan.forEach((p, i) => (i ? ctx.lineTo(x(p.vs), y(p.tvd)) : ctx.moveTo(x(p.vs), y(p.tvd)))); ctx.stroke();
    ctx.setLineDash([]);
    // drilled (plan up to the bit)
    if (cur && cur.bit_depth_m) {
      ctx.strokeStyle = css("--series-1"); ctx.lineWidth = 3; ctx.beginPath();
      let first = true;
      for (const p of well.plan) { if (p.md > cur.bit_depth_m) break; first ? ctx.moveTo(x(p.vs), y(p.tvd)) : ctx.lineTo(x(p.vs), y(p.tvd)); first = false; }
      ctx.lineTo(x(cur.vs_m), y(cur.tvd_m)); ctx.stroke();
    }
    // surveys
    ctx.fillStyle = "#9fd6b5";
    for (const sv of surveys || []) { ctx.beginPath(); ctx.arc(x(sv.vs), y(sv.tvd), 3, 0, 7); ctx.fill(); }
    // bit
    if (cur && cur.tvd_m !== undefined && cur.tvd_m !== null) {
      ctx.fillStyle = cur.state === "SAFE" ? css("--crit") : "#fff"; ctx.strokeStyle = "#000";
      ctx.beginPath(); ctx.arc(x(cur.vs_m), y(cur.tvd_m), 6, 0, 7); ctx.fill(); ctx.stroke();
      if (!opts.compact) { ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.fillText(`bit MD ${cur.bit_depth_m.toFixed(1)} m`, x(cur.vs_m) + 10, y(cur.tvd_m) - 6); }
    }
  }

  /* Mud window: pore and fracture equivalent density vs TVD, ECD history at the bit. */
  function mudWindow(canvas, st, rows) {
    const g = setup(canvas);
    if (!g || !st) return;
    const { ctx, w, h } = g;
    const L = 54, R = 12, T = 10, B = 26;
    const win = st.well.mud_window.filter((p) => p.pore !== null);
    const d0 = st.well.shoe_tvd, d1 = st.well.target_tvd;
    const ecds = rows.map((r) => r.ecd_kgm3).filter((v) => v);
    const lo = Math.min(...win.map((p) => p.pore), ...ecds, st.well.mud_density) - 40;
    const hi = Math.max(...win.map((p) => p.frac), ...ecds) + 40;
    const x = (v) => L + ((v - lo) / (hi - lo)) * (w - L - R), y = (d) => T + ((d - d0) / (d1 - d0)) * (h - T - B);
    ctx.fillStyle = css("--normal-band");
    ctx.beginPath(); win.forEach((p, i) => (i ? ctx.lineTo(x(p.pore), y(p.tvd)) : ctx.moveTo(x(p.pore), y(p.tvd))));
    [...win].reverse().forEach((p) => ctx.lineTo(x(p.frac), y(p.tvd))); ctx.closePath(); ctx.fill();
    const curve = (key, color) => { ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.beginPath(); win.forEach((p, i) => (i ? ctx.lineTo(x(p[key]), y(p.tvd)) : ctx.moveTo(x(p[key]), y(p.tvd)))); ctx.stroke(); };
    curve("pore", css("--info")); curve("frac", css("--crit"));
    ctx.strokeStyle = "#9aa3b4"; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(x(st.well.mud_density), T); ctx.lineTo(x(st.well.mud_density), h - B); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = css("--muted"); ctx.textAlign = "right";
    for (let d = Math.ceil(d0 / 200) * 200; d <= d1; d += 200) ctx.fillText(d, L - 4, y(d) + 4);
    ctx.textAlign = "center";
    const step = niceStep(hi - lo, 5);
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ctx.fillText(v, x(v), h - 8);
    ctx.fillStyle = "#fff";
    for (const r of rows) if (r.ecd_kgm3 && r.tvd_m) ctx.fillRect(x(r.ecd_kgm3) - 1.5, y(r.tvd_m) - 1.5, 3, 3);
    ctx.textAlign = "left";
    const leg = [["pore", css("--info")], ["fracture / shoe limit", css("--crit")], ["static mud", "#9aa3b4"], ["ECD at the bit", "#fff"]];
    // bottom, between the deepest pore pressure and the fracture / shoe limit: clear of the curves
    const lx = x(Math.max(...win.map((p) => p.pore))) + 10;
    let ly = h - B - leg.length * 14;
    for (const [n, c] of leg) { ctx.fillStyle = c; ctx.fillRect(lx, ly - 4, 10, 3); ctx.fillStyle = css("--muted"); ctx.fillText(n, lx + 14, ly); ly += 14; }
  }

  return { line, trajectory, mudWindow };
})();
