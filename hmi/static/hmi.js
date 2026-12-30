/* Drillbotics 2027 · FIUBA operator HMI.
   Data: GET /api/state on load, then one row per control cycle from /api/stream (SSE).
   Commands: POST /api/command; the control loop applies them through the safety supervisor. */
"use strict";

const $ = (id) => document.getElementById(id);
const S = { static: null, rows: [], journal: [], surveys: [], commands: [], screen: "driller",
            lastCmdTime: null, connected: false, lastRowAt: 0 };
const WELL_CONTROL = ["KICK", "LOSS", "KICK_RISK", "FRACTURE_RISK"];
const MAX_ROWS = 4000;

/* ---------- formatting ---------- */
const isNum = (v) => typeof v === "number" && isFinite(v);
const fmt = (v, nd = 1) => (isNum(v) ? v.toFixed(nd) : "—");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hms = (iso) => (iso ? iso.substring(11, 19) : "—");
const dur = (s) => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`; };
const last = () => S.rows[S.rows.length - 1] || {};
const alarmsOf = (r) => (r.alarms ? r.alarms.split("|").filter(Boolean) : []);
const levelOf = (name) => (S.static?.alarm_levels || {})[name] || "INFO";
const prep = (r) => { r._t = Date.parse(r.time_utc); return r; };
/* Well-control cause: an active alarm, or the cause the supervisor latched (alarms clear by
   hysteresis, the safe state stays until the operator's RESET, so the screen must too). */
const wellControlCause = (r) => alarmsOf(r).filter((a) => WELL_CONTROL.includes(a)).concat(
  r.state === "SAFE" ? WELL_CONTROL.filter((w) => new RegExp(`\\b${w}\\b`).test(r.safe_reason || "")) : []).filter((v, i, a) => a.indexOf(v) === i);
function safeSince() {
  let t = null;
  for (let i = S.rows.length - 1; i >= 0 && S.rows[i].state === "SAFE"; i--) t = S.rows[i]._t;
  return t;
}

/* ---------- data ---------- */
async function loadState() {
  const res = await fetch("/api/state", { cache: "no-store" });
  const st = await res.json();
  S.static = st.static;
  S.rows = st.history.map(prep);
  S.journal = st.journal;
  S.surveys = st.surveys;
  S.commands = st.commands;
  $("endpoint").textContent = st.static.endpoint || "—";
  $("pill-replay").classList.toggle("hidden", !st.static.read_only);
  document.querySelectorAll("#btn-safestop, #btn-reset, #targets button, #zero-gain").forEach((b) => (b.disabled = st.static.read_only));
  initTargets();
  renderAll();
}

function connect() {
  const es = new EventSource("/api/stream");
  es.onopen = () => { S.connected = true; };
  es.onerror = () => { S.connected = false; };
  es.onmessage = (ev) => {
    const r = prep(JSON.parse(ev.data));
    if (S.rows.length && r._t < last()._t) { S.rows = []; S.journal = []; S.surveys = []; }   // replay restarted
    S.rows.push(r);
    if (S.rows.length > MAX_ROWS) S.rows.splice(0, S.rows.length - MAX_ROWS);
    S.lastRowAt = Date.now();
    for (const name of (r.event || "").split("|").filter(Boolean))
      S.journal.push({ time_utc: r.time_utc, event: name, level: levelOf(name), md: r.bit_depth_m, mode: r.mode, state: r.state });
    if (S.journal.length > 500) S.journal.splice(0, S.journal.length - 500);
    if (S._prevMode === "SURVEYING" && r.mode !== "SURVEYING" && isNum(r.bit_depth_m))
      S.surveys.push({ time_utc: r.time_utc, md: r.bit_depth_m, tvd: r.tvd_m, vs: r.vs_m, inc: r.inc_deg, source: "reference trajectory" });
    S._prevMode = r.mode;
    if (r.last_command && r.last_command.time_utc !== S.lastCmdTime) {
      S.lastCmdTime = r.last_command.time_utc;
      S.commands.push(r.last_command);
      const c = r.last_command;
      toast(`${c.cmd}: ${c.result}${c.detail ? " — " + c.detail : ""}`, c.result === "rejected");
    }
    renderAll();
  };
}

async function command(payload) {
  try {
    const res = await fetch("/api/command", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const out = await res.json();
    if (!res.ok) toast(out.error || "command refused", true);
    else if (payload.cmd === "ack" || payload.cmd === "zero_gain") toast(`${payload.cmd}: applied`);
    else toast(`${payload.cmd}: sent to the control loop`);
  } catch (e) { toast("HMI server unreachable", true); }
}

/* ---------- global status (always visible) ---------- */
function renderStatus() {
  const r = last();
  const safe = r.state === "SAFE";
  $("st-supervisor").textContent = r.state ? (safe ? "SAFE STATE" : "AUTO") : "—";
  $("cell-supervisor").classList.toggle("crit", safe);
  $("st-reason").textContent = safe ? (r.safe_reason || "latched — operator reset required") : "set-points authorized";
  $("st-mode").textContent = (r.mode || "—").replace("_", " ");
  const pend = r.modes && r.modes.pending ? `going off bottom: ${r.modes.pending}` : (r.interlock && r.mode === "OFF_BOTTOM" && !r.interlock.released ? `interlock: flow ≥ ${r.interlock.flow_min} L/min for ${r.interlock.hold_s} s` : "");
  $("st-mode-sub").textContent = pend;

  const active = alarmsOf(r);
  const wc = wellControlCause(r);
  const cell = $("cell-well");
  cell.classList.remove("crit", "warn");
  if (wc.length) { $("st-well").textContent = "WELL CONTROL ALERT"; $("st-well-sub").textContent = wc.join(", ") + (safe ? " · latched" : ""); cell.classList.add("crit"); }
  else if (r.alarm_level === "CRITICAL") { $("st-well").textContent = "CRITICAL"; $("st-well-sub").textContent = active.join(", "); cell.classList.add("crit"); }
  else if (r.alarm_level === "WARNING") { $("st-well").textContent = "WARNING"; $("st-well-sub").textContent = active.join(", "); cell.classList.add("warn"); }
  else if (safe) { $("st-well").textContent = "SECURED"; $("st-well-sub").textContent = "safe state: drilling off, circulating"; cell.classList.add("warn"); }
  else { $("st-well").textContent = r.state ? "NORMAL" : "—"; $("st-well-sub").textContent = r.layer ? `layer ${r.layer} · TVD ${fmt(r.tvd_m, 1)} m` : ""; }

  $("st-rop").textContent = fmt(r.rop_mh, 1);
  $("st-rpm").textContent = fmt(r.rpm ?? r.rpm_sp, 0);
  $("st-bitrpm").textContent = fmt(r.bit_rpm, 0);
  $("st-mse").textContent = fmt(r.mse_MPa, 0);
  $("st-ccs").textContent = isNum(r.ccs_MPa) ? `/ ${fmt(r.ccs_MPa, 0)} MPa` : "MPa";

  // alarm timer: time in the latched safe state, else since the newest active CRITICAL alarm
  const crit = active.filter((a) => levelOf(a) === "CRITICAL");
  const since = safe ? safeSince() : null;
  if (since !== null) {
    $("st-timer").textContent = dur((r._t - since) / 1000);
    $("st-timer-sub").textContent = "in safe state (latched)";
  } else if (crit.length) {
    const since = Math.max(...crit.map((a) => onset(a)));
    $("st-timer").textContent = dur((r._t - since) / 1000);
    $("st-timer-sub").textContent = crit.join(", ");
  } else { $("st-timer").textContent = "00:00"; $("st-timer-sub").textContent = "no critical alarm"; }

  // header pills
  const opc = $("pill-opc");
  opc.className = "pill";
  if (r.link_up === false) { opc.textContent = "OPC UA LINK DOWN"; opc.classList.add("pill-crit"); }
  else if (isNum(r.rtt_ms)) { opc.textContent = `OPC UA ${fmt(r.rtt_ms, 1)} ms`; opc.classList.add(r.rtt_ms > (S.static?.link?.slow_rtt_ms || 250) ? "pill-warn" : "pill-ok"); }
  else opc.textContent = S.static?.read_only ? "OPC UA (replay)" : "OPC UA —";
  const stale = !S.connected || (Date.now() - S.lastRowAt > 5000 && !S.static?.read_only);
  const hp = $("pill-hmi");
  hp.className = "pill " + (stale ? "pill-crit" : "pill-ok");
  hp.textContent = stale ? "HMI STREAM LOST" : "HMI live";
}

function onset(name) {
  let t = last()._t;
  for (let i = S.rows.length - 1; i >= 0; i--) { if (!alarmsOf(S.rows[i]).includes(name)) break; t = S.rows[i]._t; }
  return t;
}

/* ---------- persistent safe-stop bar ---------- */
function renderFooter() {
  const r = last();
  const active = alarmsOf(r);
  const acked = new Set(r.acknowledged || []);
  const order = { CRITICAL: 0, WARNING: 1, INFO: 2 };
  const sorted = active.sort((a, b) => order[levelOf(a)] - order[levelOf(b)] || onset(b) - onset(a));
  const latched = r.state === "SAFE" ? `<span class="alarm CRITICAL">SAFE STATE LATCHED${r.safe_reason ? " · " + esc(r.safe_reason) : ""}</span>` : "";
  $("banner").innerHTML = latched + (sorted.length
    ? sorted.slice(0, 5).map((a) => `<span class="alarm ${levelOf(a)} ${acked.has(a) || levelOf(a) === "INFO" ? "" : "unack"}">${esc(a)}</span>`).join("")
    : (latched ? "" : '<span class="muted">No active alarms</span>'));
  const n = { CRITICAL: 0, WARNING: 0, INFO: 0 };
  active.forEach((a) => n[levelOf(a)]++);
  [["n-crit", "CRITICAL"], ["n-warn", "WARNING"], ["n-info", "INFO"]].forEach(([id, lv]) => { $(id).textContent = n[lv]; $(id).classList.toggle("on", n[lv] > 0); });
  const badge = $("tab-alarm-count");
  badge.textContent = n.CRITICAL + n.WARNING;
  badge.classList.toggle("hidden", !(n.CRITICAL + n.WARNING));
  if (!S.static?.read_only) $("btn-reset").disabled = r.state !== "SAFE";
}

/* ---------- screen 2: driller ---------- */
function windowRows() {
  const span = +$("window").value * 1000;
  const t1 = last()._t || Date.now();
  return { t0: t1 - span, t1 };
}

function renderDriller() {
  const r = last();
  const st = S.static;
  $("p-md").textContent = fmt(r.bit_depth_m, 2);
  $("p-tvd").textContent = fmt(r.tvd_m, 2);
  $("p-vs").textContent = fmt(r.vs_m, 2);
  $("p-hole").textContent = fmt(r.hole_depth_m, 2);
  $("p-off").textContent = fmt(r.off_bottom_m, 2);
  $("p-inc").textContent = fmt(r.inc_deg, 1);
  $("p-layer").textContent = r.layer ? `L${r.layer} · CCS ${fmt(r.ccs_MPa, 1)} MPa` : "—";
  $("p-litho").textContent = r.lithology || "—";
  $("p-survey").textContent = fmt(r.modes?.next_survey_md, 1);
  HMICharts.trajectory($("c-minimap"), st, r, S.surveys, { compact: true });

  const lim = st.limits, ml = st.measurement_limits;
  const { t0, t1 } = windowRows();
  const C = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const sp = { color: C("--series-2"), dash: [5, 3], width: 1.3 };
  HMICharts.line($("c-wob"), S.rows, { t0, t1, yMin: 0, shadeSafe: true, band: { lo: 0, hi: lim.wob_sp.max },
    series: [{ key: "wob_kN", color: C("--series-1"), label: "WOB" }, { key: "wob_sp_kN", ...sp, label: "set-point" }],
    limits: [{ y: lim.wob_sp.max, label: `${lim.wob_sp.max} kN buckling / SF`, fit: false }] });
  HMICharts.line($("c-rpm"), S.rows, { t0, t1, yMin: 0, shadeSafe: true,
    series: [{ key: "rpm", color: C("--series-1"), label: "surface" }, { key: "bit_rpm", color: C("--series-3"), label: "bit" }, { key: "rpm_sp", ...sp, label: "set-point" }],
    limits: [{ y: lim.rpm_sp.max, label: `${lim.rpm_sp.max} rev/min`, fit: false }] });
  HMICharts.line($("c-torque"), S.rows, { t0, t1, yMin: 0, shadeSafe: true,
    series: [{ key: "torque_kNm", color: C("--series-1"), label: "torque" }, { key: "torque_cap_kNm", color: C("--crit"), dash: [6, 4], width: 1, label: "top-drive cap" }] });
  HMICharts.line($("c-spp"), S.rows, { t0, t1, yMin: 0, shadeSafe: true, band: { lo: 0, hi: ml.spp?.max },
    series: [{ key: "spp_MPa", color: C("--series-1"), label: "SPP" }], limits: [{ y: ml.spp?.max, label: `${ml.spp?.max} MPa`, fit: false }] });
  HMICharts.line($("c-flow"), S.rows, { t0, t1, yMin: 0, shadeSafe: true,
    series: [{ key: "flow_in_Lmin", color: C("--series-1"), label: "in" }, { key: "flow_out_Lmin", color: C("--series-3"), label: "out" }, { key: "flow_sp_Lmin", ...sp, label: "set-point" }],
    limits: [{ y: ml.flow_in?.min, label: `Qmin ${ml.flow_in?.min}`, color: C("--warn") }] });
  HMICharts.line($("c-rop"), S.rows, { t0, t1, yMin: 0, shadeSafe: true,
    series: [{ key: "rop_mh", color: C("--series-1"), label: "ROP m/h" }, { fn: (x) => (isNum(x.mse_MPa) ? x.mse_MPa / 10 : null), color: C("--series-3"), label: "MSE/10 MPa" }, { fn: (x) => (isNum(x.ccs_MPa) ? x.ccs_MPa / 10 : null), color: C("--g-pos"), dash: [3, 3], label: "CCS/10 MPa" }] });

  // bit load: axial (down) and torsional (to the side)
  const wobMax = lim.wob_sp.max, wobScale = wobMax * 1.15;
  const wob = isNum(r.wob_kN) ? r.wob_kN : r.wob_sp_kN;
  setVBar("bar-axial", wob, r.wob_sp_kN, wobMax, wobScale);
  $("l-wob").textContent = fmt(wob, 1);
  $("l-wob-lim").textContent = `${wobMax} kN`;
  const cap = r.torque_cap_kNm ?? ml.torque?.max, tScale = (ml.torque?.max || 36) * 1.15;
  setHBar("bar-torque", r.torque_kNm, cap, tScale);
  $("l-torque").textContent = fmt(r.torque_kNm, 2);
  $("l-torque-cap").textContent = isNum(cap) ? `${fmt(cap, 1)} kN·m` : "—";

  const bars = [
    { name: "SPP", v: r.spp_MPa, unit: "MPa", nd: 2, lo: 0, hi: ml.spp?.max * 1.15, band: [0, ml.spp?.max], crit: (v) => v > ml.spp?.max },
    { name: "Flow in", v: r.flow_in_Lmin, unit: "L/min", nd: 0, lo: 0, hi: lim.flow_sp.max * 1.05, band: [ml.flow_in?.min, lim.flow_sp.max], warn: (v) => r.drill_enable && v < ml.flow_in?.min },
    { name: "ECD", v: r.ecd_kgm3, unit: "kg/m³", nd: 0, lo: (r.pore_kgm3 || 1000) - 80, hi: (r.frac_kgm3 || 1450) + 60, band: [r.pore_kgm3, r.frac_kgm3], crit: (v) => (isNum(r.frac_kgm3) && v > r.frac_kgm3) || (isNum(r.pore_kgm3) && v < r.pore_kgm3) },
    { name: "SSI", v: r.ssi, unit: "", nd: 2, lo: 0, hi: 1.3, band: [0, st.alarms.ssi_warning], warn: (v) => v >= st.alarms.ssi_warning, crit: (v) => v >= st.alarms.ssi_critical },
    { name: "Hookload", v: r.hookload_kN, unit: "kN", nd: 0, lo: 0, hi: 900, band: [0, 894] },
    { name: "Flow out − in", v: isNum(r.flow_out_Lmin) && isNum(r.flow_in_Lmin) ? r.flow_out_Lmin - r.flow_in_Lmin : null, unit: "L/min", nd: 0, lo: -400, hi: 400, band: [-st.alarms.flow_threshold_Lmin, st.alarms.flow_threshold_Lmin], crit: (v) => Math.abs(v) > st.alarms.flow_threshold_Lmin },
  ];
  $("loadbars").innerHTML = bars.map((b) => {
    const pos = (v) => (isNum(v) ? Math.max(0, Math.min(100, ((v - b.lo) / (b.hi - b.lo)) * 100)) : null);
    const bl = pos(b.band[0] ?? b.lo), bh = pos(b.band[1] ?? b.hi), m = pos(b.v);
    const cls = isNum(b.v) && b.crit && b.crit(b.v) ? "crit" : isNum(b.v) && b.warn && b.warn(b.v) ? "warn" : "";
    return `<div class="lb"><span class="name">${b.name}</span><div class="track"><div class="band" data-left="${bl ?? 0}" data-width="${Math.max(0, (bh ?? 100) - (bl ?? 0))}"></div>${m === null ? "" : `<div class="mark ${cls}" data-left="${m}"></div>`}</div><span class="num">${fmt(b.v, b.nd)} ${b.unit}</span></div>`;
  }).join("");
  // positions through the CSSOM: the Content-Security-Policy forbids inline style attributes
  $("loadbars").querySelectorAll("[data-left]").forEach((el) => {
    el.style.left = el.dataset.left + "%";
    if (el.dataset.width !== undefined) el.style.width = el.dataset.width + "%";
  });
  $("l-sent").textContent = isNum(r.wob_sp_kN) ? `${fmt(r.wob_sp_kN, 1)} kN · ${fmt(r.rpm_sp, 0)} rev/min · ${fmt(r.flow_sp_Lmin, 0)} L/min` : "—";
  const il = r.interlock;
  $("l-interlock").textContent = il ? (il.released ? "released" : `holding (${fmt(il.flow_ok_s, 0)} / ${il.hold_s} s at ≥ ${il.flow_min} L/min)`) : "—";
}

function setVBar(id, v, sp, lim, scale) {
  const el = $(id), pct = (x) => Math.max(0, Math.min(100, (x / scale) * 100));
  el.querySelector(".band").style.height = pct(lim) + "%";
  const f = el.querySelector(".fill");
  f.style.top = 100 - pct(v || 0) + "%"; f.style.height = pct(v || 0) + "%";
  f.className = "fill" + (v > lim ? " crit" : v > 0.9 * lim ? " warn" : "");
  el.querySelector(".sp").style.bottom = pct(sp || 0) + "%";
  el.querySelector(".lim").style.bottom = pct(lim) + "%";
}

function setHBar(id, v, cap, scale) {
  const el = $(id), pct = (x) => Math.max(0, Math.min(100, (x / scale) * 100));
  el.querySelector(".band").style.width = pct(cap || 0) + "%";
  const f = el.querySelector(".fill");
  f.style.width = pct(v || 0) + "%";
  f.className = "fill" + (v > cap ? " crit" : v > 0.9 * cap ? " warn" : "");
  el.querySelector(".lim").style.left = pct(cap || 0) + "%";
}

function initTargets() {
  const r = last(), f = $("targets");
  const t = r.targets || {};
  f.wob_kN.value = t.wob_kN ?? 80; f.rpm.value = t.rpm ?? 120; f.flow_Lmin.value = t.flow_Lmin ?? 1800;
  const lim = S.static.limits;
  f.wob_kN.max = lim.wob_sp.max; f.rpm.max = lim.rpm_sp.max; f.flow_Lmin.max = lim.flow_sp.max;
}

/* ---------- screen 3: trajectory ---------- */
function renderTrajectory() {
  HMICharts.trajectory($("c-traj"), S.static, last(), S.surveys);
  HMICharts.mudWindow($("c-window"), S.static, S.rows);
  $("t-surveys").innerHTML = S.surveys.length
    ? S.surveys.slice().reverse().map((s) => `<tr><td>${hms(s.time_utc)}</td><td>${fmt(s.md, 2)}</td><td>${fmt(s.tvd, 2)}</td><td>${fmt(s.vs, 2)}</td><td>${fmt(s.inc, 2)}</td><td class="muted">${esc(s.source)}</td></tr>`).join("")
    : '<tr><td colspan="6" class="muted">No stations yet (next at the MD shown on the Driller screen).</td></tr>';
}

/* ---------- screen 4: alarms ---------- */
function renderAlarms() {
  const r = last();
  const acked = new Set(r.acknowledged || []);
  const active = alarmsOf(r);
  $("t-active").innerHTML = active.length
    ? active.map((a) => { const lv = levelOf(a), t = onset(a); return `<tr class="${lv.toLowerCase().slice(0, 4)}"><td class="lvl ${lv}">${lv}</td><td><b>${esc(a)}</b></td><td>${hms(new Date(t).toISOString())}</td><td>${dur((r._t - t) / 1000)}</td><td>${acked.has(a) || lv === "INFO" ? "acknowledged" : '<span class="bad">UNACK</span>'}</td><td>${S.static.read_only ? "" : `<button class="btn btn-small" data-ack="${esc(a)}">ACK</button>`}</td></tr>`; }).join("")
    : '<tr><td colspan="6" class="muted">No active alarms.</td></tr>';
  $("t-journal").innerHTML = S.journal.slice().reverse().slice(0, 300).map((j) =>
    `<tr class="${j.level.toLowerCase().slice(0, 4)}"><td>${hms(j.time_utc)}</td><td class="lvl ${j.level}">${j.level}</td><td>${esc(j.event)}</td><td>${fmt(j.md, 2)}</td><td>${esc(j.mode || "")}</td><td><button class="btn btn-small" data-explain="${esc(j.event)}" data-time="${esc(j.time_utc)}">Explain</button></td></tr>`).join("")
    || '<tr><td colspan="6" class="muted">No events yet.</td></tr>';
  $("t-commands").innerHTML = S.commands.slice().reverse().slice(0, 30).map((c) =>
    `<tr><td>${hms(c.time_utc)}</td><td>${esc(c.cmd)} ${esc(Object.entries(c.args || {}).map(([k, v]) => `${k}=${v}`).join(" "))}</td><td class="${c.result === "rejected" ? "bad" : "ok"}">${esc(c.result)}</td><td class="muted">${esc(c.detail)}</td></tr>`).join("")
    || '<tr><td colspan="4" class="muted">No operator commands.</td></tr>';
}

/* ---------- screen 5: well control & diagnostics ---------- */
function renderWellControl() {
  const r = last(), st = S.static, { t0, t1 } = windowRows();
  const C = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const thr = st.alarms.flow_threshold_Lmin;
  HMICharts.line($("c-balance"), S.rows, { t0, t1, shadeSafe: true, band: { lo: -thr, hi: thr },
    series: [{ fn: (x) => (isNum(x.flow_out_Lmin) && isNum(x.flow_in_Lmin) ? x.flow_out_Lmin - x.flow_in_Lmin : null), color: C("--series-1"), label: "out − in" }],
    limits: [{ y: thr, label: `kick +${thr}` }, { y: -thr, label: `loss −${thr}`, color: C("--warn") }] });
  HMICharts.line($("c-gain"), S.rows, { t0, t1, shadeSafe: true, series: [{ key: "gain_L", color: C("--series-1"), label: "gain L" }], limits: [{ y: 0, color: "#555" }] });
  HMICharts.line($("c-ecd"), S.rows, { t0, t1, shadeSafe: true,
    series: [{ key: "ecd_kgm3", color: C("--series-1"), label: "ECD" }, { key: "pore_kgm3", color: C("--info"), dash: [5, 3], label: "pore" }, { key: "frac_kgm3", color: C("--crit"), dash: [5, 3], label: "fracture / shoe" }] });
  HMICharts.line($("c-ssi"), S.rows, { t0, t1, yMin: 0, yMax: 1.2, shadeSafe: true, band: { lo: 0, hi: st.alarms.ssi_warning },
    series: [{ key: "ssi", color: C("--series-1"), label: "SSI" }],
    limits: [{ y: st.alarms.ssi_warning, label: "warning", color: C("--warn") }, { y: st.alarms.ssi_critical, label: "stick-slip" }] });
  $("w-gain").textContent = fmt(r.gain_L, 1);
  $("w-gain-note").textContent = r.gain_paused ? "paused: warm-up after a pump-rate change (same as the kick detector)" : "integrating flow out − in";
  $("w-delta").textContent = isNum(r.flow_out_Lmin) && isNum(r.flow_in_Lmin) ? fmt(r.flow_out_Lmin - r.flow_in_Lmin, 0) : "—";
  $("w-thr").textContent = thr;
  $("w-ecd").textContent = isNum(r.ecd_kgm3) ? `${fmt(r.ecd_kgm3, 0)} in [${fmt(r.pore_kgm3, 0)}, ${fmt(r.frac_kgm3, 0)}]` : "—";

  const event = wellControlCause(r)[0];
  const state = $("w-check-state");
  state.className = "pill " + (event ? "pill-crit" : "");
  state.textContent = event ? `ACTIVE · ${event}` : "standby";
  const safe = r.state === "SAFE";
  const steps = [
    ["Drilling stopped (drill enable off, WOB 0)", safe && !r.drill_enable && (r.wob_sp_kN || 0) === 0],
    ["Rotation stopped (RPM set-point 0)", safe && (r.rpm_sp || 0) === 0],
    [`Circulation kept above Q<sub>min</sub> (${st.measurement_limits.flow_in?.min} L/min)`, safe && (r.flow_in_Lmin || 0) >= (st.measurement_limits.flow_in?.min || 0)],
    ["Flow check: confirm flow out − in trend", null],
    ["Record gain volume (totalizer)", null],
    ["Shut-in, SIDPP / SICP", "na"],
    ["Notify the company representative; do not reset until the cause is understood", null],
  ];
  $("checklist").innerHTML = steps.map(([t, ok]) => `<li class="${ok === "na" ? "na" : ok ? "done" : "todo"}">${ok === true ? "✔ " : ""}${t}${ok === "na" ? " — not published by the virtual case" : ""}</li>`).join("");
}

/* ---------- screen 6: connection health ---------- */
function renderConnection() {
  const r = last(), st = S.static, { t0, t1 } = windowRows();
  const C = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  HMICharts.line($("c-rtt"), S.rows, { t0, t1, yMin: 0, series: [{ key: "rtt_ms", color: C("--series-1"), label: "rtt" }, { key: "read_ms", color: C("--series-3"), label: "read" }],
    limits: [{ y: st.link.slow_rtt_ms, label: `slow ${st.link.slow_rtt_ms} ms`, color: C("--warn"), fit: false }] });
  HMICharts.line($("c-age"), S.rows, { t0, t1, yMin: 0, series: [{ key: "link_age_s", color: C("--series-1"), label: "age" }],
    limits: [{ y: st.link.timeout_s, label: `trip ${st.link.timeout_s} s` }] });
  const down = r.link_up === false;
  const tiles = [
    ["OPC UA link", down ? "DOWN" : r.link_up ? "UP" : st.read_only ? "replay" : "—", down],
    ["Endpoint", st.endpoint || "—"],
    ["Probe round trip", isNum(r.rtt_ms) ? `${fmt(r.rtt_ms, 2)} ms` : "—"],
    ["Since last answer", isNum(r.link_age_s) ? `${fmt(r.link_age_s, 2)} s` : "—", r.link_age_s > st.link.timeout_s],
    ["Measurements", st.sample_hz ? `subscription ${st.sample_hz} Hz` : "direct read / replay"],
    ["Loop period", `${st.loop_period_s} s`],
    ["Loop / link watchdog", `${st.watchdog_s} s / ${st.link.timeout_s} s`],
    ["HMI clients", r.clients ?? "—"],
  ];
  $("conn-tiles").innerHTML = tiles.map(([l, v, bad]) => `<div class="tile ${bad ? "crit" : ""}"><div class="lbl">${l}</div><div class="val">${esc(v)}</div></div>`).join("");
  $("t-signals").innerHTML = st.signals.length
    ? st.signals.map((s) => `<tr><td>${esc(s.role)}</td><td>${esc(s.browse_name)}</td><td class="mono">${esc(s.nodeid)}</td><td>${esc(s.unit)}</td><td>${s.write ? "Write" : "Read"}</td><td>${s.required ? "Required" : "Optional"}</td></tr>`).join("")
    : '<tr><td colspan="6" class="muted">Discovery table available in the live interface (python main.py --hmi).</td></tr>';
}

/* ---------- screen 7: end of well ---------- */
async function generateEow() {
  $("eow-out").innerHTML = '<p class="muted">Generating…</p>';
  const res = await fetch("/api/eow", { cache: "no-store" });
  const out = await res.json();
  if (!res.ok) { $("eow-out").innerHTML = `<p class="bad">${esc(out.error)}</p>`; return; }
  const s = out.summary, i = out.integrity;
  const tile = (l, v, bad) => `<div class="tile ${bad ? "crit" : ""}"><div class="lbl">${l}</div><div class="val">${v}</div></div>`;
  const lim = Object.entries(s.limits).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${fmt(v.value, 2)}</td><td>${v.limit ?? "—"}</td><td>${v.margin_pct ?? "—"} %</td><td class="${v.within ? "ok" : "bad"}">${v.within === null ? "—" : v.within ? "within" : "EXCEEDED"}</td></tr>`).join("");
  const layers = Object.entries(s.by_layer).map(([k, v]) => `<tr><td>${k}</td><td>${v.rows}</td><td>${v.depth_m ? v.depth_m.join(" – ") : "—"}</td><td>${fmt(v.mean_ccs_MPa, 1)}</td><td>${fmt(v.mean_mse_MPa, 0)}</td><td>${fmt(v.efficiency_ccs_over_mse, 3)}</td><td>${fmt(v.mean_rop_mh, 1)}</td></tr>`).join("");
  const eps = s.alarms.episodes.slice(0, 60).map((e) => `<tr class="${e.level.toLowerCase().slice(0, 4)}"><td class="lvl ${e.level}">${e.level}</td><td>${esc(e.name)}</td><td>${hms(e.raised_utc)}</td><td>${hms(e.cleared_utc)}</td><td>${fmt(e.duration_s, 0)} s</td></tr>`).join("");
  $("eow-out").innerHTML = `
    <div class="tiles">
      ${tile("CSV integrity", i.ok ? "PASS" : "FAIL", !i.ok)}${tile("Rows / mean rate", `${i.rows} / ${fmt(i.mean_rate_hz, 2)} Hz`)}${tile("Largest gap", `${fmt(i.max_gap_s, 3)} s`, i.slow_gaps > 0)}
      ${tile("Duration", `${fmt(s.duration_s, 0)} s`)}${tile("Footage", `${fmt(s.depth.footage_m, 3)} m`)}${tile("Average ROP", `${fmt(s.rop.average_mh, 1)} m/h`)}
      ${tile("Drilling / safe time", `${fmt(s.time.drilling_s, 0)} / ${fmt(s.time.safe_s, 0)} s`)}${tile("Trips", s.trips.length, s.trips.length > 0)}
      ${tile("Alarm episodes C / W / I", `${s.alarms.count_by_level.CRITICAL} / ${s.alarms.count_by_level.WARNING} / ${s.alarms.count_by_level.INFO}`)}
    </div>
    <div class="two-col">
      <div><h3>Limits and margins</h3><table class="tbl"><thead><tr><th>Quantity</th><th>Value</th><th>Limit</th><th>Margin</th><th></th></tr></thead><tbody>${lim}</tbody></table>
           <h3 class="mt">MSE vs. CCS by layer</h3><table class="tbl"><thead><tr><th>Layer</th><th>Rows</th><th>MD m</th><th>CCS MPa</th><th>MSE MPa</th><th>CCS/MSE</th><th>ROP m/h</th></tr></thead><tbody>${layers || '<tr><td colspan="7" class="muted">—</td></tr>'}</tbody></table></div>
      <div><h3>Alarm episodes</h3><div class="scroll"><table class="tbl"><thead><tr><th>Level</th><th>Alarm</th><th>Raised</th><th>Cleared</th><th>Duration</th></tr></thead><tbody>${eps || '<tr><td colspan="5" class="muted">None.</td></tr>'}</tbody></table></div></div>
    </div>`;
}

/* ---------- Edge-AI explanation dialog ---------- */
async function explain(event, time) {
  const body = $("explain-body");
  body.innerHTML = '<p class="muted">Explaining from the run CSV…</p>';
  $("dlg-explain").showModal();
  const res = await fetch(`/api/explain?event=${encodeURIComponent(event)}&time=${encodeURIComponent(time || "")}`, { cache: "no-store" });
  const out = await res.json();
  if (!res.ok) { body.innerHTML = `<p class="bad">${esc(out.error)}</p>`; return; }
  const d = out.doc;
  const ev = d.evidence.slice(0, 14).map((e) => `<tr><td>${esc(e.column)}</td><td>${hms(e.time_utc)}</td><td>${typeof e.value === "number" ? fmt(e.value, 2) : esc(e.value)}</td><td class="muted">${esc(e.role)}</td></tr>`).join("");
  body.innerHTML = `
    <p class="explain-text">${esc(d.explanation)}</p>
    <p class="muted">Rig state: ${esc(d.rig_state.before)} → <b>${esc(d.rig_state.at)}</b> → ${esc(d.rig_state.after)} · engine ${esc(d.engine)} · ${d.inference_ms} ms ·
      grounding <span class="${out.grounded ? "ok" : "bad"}">${out.grounded ? "verified against the CSV" : "FAILED"}</span></p>
    <div class="explain-grid">
      <div><h3>Likely causes</h3><ul>${d.likely_causes.map((c) => `<li>${esc(c)}</li>`).join("") || '<li class="muted">— (informational event)</li>'}</ul>
           <h3>Recommended actions</h3><ul>${d.recommended_actions.map((c) => `<li>${esc(c)}</li>`).join("") || '<li class="muted">— (no action required)</li>'}</ul></div>
      <div><h3>Evidence (CSV cells)</h3><table class="tbl"><thead><tr><th>Column</th><th>Time</th><th>Value</th><th>Role</th></tr></thead><tbody>${ev}</tbody></table></div>
    </div>`;
}

/* ---------- toast ---------- */
let toastTimer = null;
function toast(msg, bad = false) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast" + (bad ? " bad" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 4500);
}

/* ---------- render loop ---------- */
let pending = false;
function renderAll() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => {
    pending = false;
    if (!S.static) return;
    renderStatus();
    renderFooter();
    ({ driller: renderDriller, trajectory: renderTrajectory, alarms: renderAlarms, wellcontrol: renderWellControl, connection: renderConnection, eow: () => {} })[S.screen]();
  });
}

function show(screen) {
  S.screen = screen;
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.screen === screen));
  document.querySelectorAll(".screen").forEach((s) => s.classList.toggle("active", s.id === `screen-${screen}`));
  renderAll();
}

/* ---------- wiring ---------- */
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.screen)));
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" || document.querySelector("dialog[open]")) return;
    const map = { 1: "driller", 2: "trajectory", 3: "alarms", 4: "wellcontrol", 5: "connection", 6: "eow" };
    if (map[e.key]) show(map[e.key]);
  });
  $("window").addEventListener("change", renderAll);
  window.addEventListener("resize", renderAll);
  $("btn-safestop").addEventListener("click", () => command({ cmd: "safe_stop" }));   // one action, no confirmation
  $("btn-reset").addEventListener("click", () => { $("dlg-reset-reason").textContent = last().safe_reason ? `Trip cause: ${last().safe_reason}` : ""; $("dlg-reset").showModal(); });
  $("dlg-reset-cancel").addEventListener("click", () => $("dlg-reset").close());
  $("dlg-reset-ok").addEventListener("click", () => { $("dlg-reset").close(); command({ cmd: "reset" }); });
  $("btn-ack").addEventListener("click", () => command({ cmd: "ack", alarm: "all" }));
  $("ack-all-2").addEventListener("click", () => command({ cmd: "ack", alarm: "all" }));
  $("zero-gain").addEventListener("click", () => command({ cmd: "zero_gain" }));
  $("targets").addEventListener("submit", (e) => {
    e.preventDefault();
    const f = e.target, p = { cmd: "targets" };
    for (const k of ["wob_kN", "rpm", "flow_Lmin"]) if (f[k].value !== "") p[k] = +f[k].value;
    command(p);
  });
  document.body.addEventListener("click", (e) => {
    const a = e.target.closest("[data-ack]"), x = e.target.closest("[data-explain]");
    if (a) command({ cmd: "ack", alarm: a.dataset.ack });
    if (x) explain(x.dataset.explain, x.dataset.time);
  });
  $("explain-last").addEventListener("click", () => {
    const j = S.journal.filter((x) => x.level !== "INFO").pop() || S.journal[S.journal.length - 1];
    if (j) explain(j.event, j.time_utc); else toast("No events in this run yet");
  });
  $("dlg-explain-close").addEventListener("click", () => $("dlg-explain").close());
  $("eow-generate").addEventListener("click", generateEow);
  setInterval(() => { $("clock").textContent = new Date().toISOString().substring(11, 19); renderStatus(); }, 1000);
  loadState().then(connect).catch(() => toast("Cannot reach the HMI server", true));
});
