"""Explain-This-Event: why did this alarm / trip happen? Answered from the run CSV only.

For one occurrence of an event (KICK, STICK_SLIP, LIMIT_TORQUE, LINK_LOST...)
it builds a JSON document (schema/explain_event.schema.json) with:

  - the rig state before / at / after the event and a text description of the row;
  - evidence: exact CSV cells (time_utc + column + value) at the event and at the
    extremes of the look-back window;
  - statistics (min / max / mean) recomputed over the window;
  - an explanation, likely causes and recommended actions from a rule table;
  - inference_ms, the time it took (the budget on the edge device).

verify_grounding() re-reads the CSV and checks every cited number, so a future
language model that rewrites `explanation` cannot invent data.

    python -m edge_ai.explain --csv runs/drilling_timeseries.csv --all --out runs/explanations.json
    python -m edge_ai.explain --csv runs/drilling_timeseries.csv --event STICK_SLIP --occurrence 0
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import yaml

from edge_ai.rig_state import describe, rig_state

SCHEMA_PATH = Path(__file__).with_name("schema") / "explain_event.schema.json"
SCHEMA_VERSION = "0.1"
ENGINE = "rules-v0"


@dataclass
class Rule:
    columns: list[str]                       # channels to look at (first = main one)
    summary: str                             # format string over the statistics (see _namespace)
    causes: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    lookahead_s: float = 0.0                 # also look this far after the event (e.g. how long an outage lasted)


# Knowledge base. Thresholds are not repeated here: they are in config/config.yaml.
RULES: dict[str, Rule] = {
    "KICK": Rule(["flow_out_Lmin", "flow_in_Lmin", "spp_MPa", "ecd_kgm3"],
                 "Flow out rose to {flow_out_Lmin_max} L/min against {flow_in_Lmin_at} L/min in "
                 "(a gain of about {gain} L/min).",
                 ["formation influx: pore pressure above the ECD in the open hole"],
                 ["the supervisor has stopped drilling; confirm with the operator", "check pit volume / flow check",
                  "raise MPD back-pressure only under the well-control procedure"]),
    "LOSS": Rule(["flow_out_Lmin", "flow_in_Lmin", "spp_MPa", "ecd_kgm3"],
                 "Flow out fell to {flow_out_Lmin_min} L/min against {flow_in_Lmin_at} L/min in "
                 "(about {loss} L/min lost).",
                 ["lost circulation: ECD above the fracture limit", "washout or surface leak (check SPP)"],
                 ["the supervisor has stopped drilling", "reduce flow / ECD within the mud window"]),
    "KICK_RISK": Rule(["ecd_kgm3", "bit_depth_m", "flow_in_Lmin"],
                      "ECD at the bit was {ecd_kgm3_at} kg/m³ (window minimum {ecd_kgm3_min}), below the "
                      "pore-pressure equivalent at {bit_depth_m_at} m.",
                      ["mud weight / back-pressure too low for this depth"],
                      ["raise ECD (flow or MPD back-pressure) within the mud window"]),
    "FRACTURE_RISK": Rule(["ecd_kgm3", "bit_depth_m", "flow_in_Lmin"],
                          "ECD at the bit reached {ecd_kgm3_max} kg/m³, above the fracture limit at "
                          "{bit_depth_m_at} m (the lower of the local gradient and the shoe).",
                          ["flow rate or back-pressure too high", "cuttings loading the annulus"],
                          ["reduce flow / back-pressure", "check hole cleaning"]),
    "STICK_SLIP": Rule(["ssi", "bit_rpm", "rpm_sp", "wob_sp_kN", "torque_kNm"],
                       "SSI reached {ssi_max} while bit RPM swung between {bit_rpm_min} and {bit_rpm_max} "
                       "rev/min at a surface set-point of {rpm_sp_before} rev/min and WOB {wob_sp_kN_before} kN.",
                       ["torsional stick-slip: high WOB with low RPM", "formation change (check layer / CCS)"],
                       ["the controller lowers WOB / raises RPM", "keep MSE close to CCS"]),
    "SSI_WARNING": Rule(["ssi", "bit_rpm", "rpm_sp", "wob_sp_kN"],
                        "SSI rose to {ssi_max} (warning level) with bit RPM between {bit_rpm_min} and "
                        "{bit_rpm_max} rev/min.",
                        ["onset of torsional vibration"], ["watch the trend; reduce WOB if it keeps rising"]),
    "LIMIT_TORQUE": Rule(["torque_kNm", "rpm_sp", "wob_sp_kN"],
                         "Surface torque reached {torque_kNm_max} kN·m at {rpm_sp_before} rev/min, above the "
                         "top-drive soft cap for that speed.",
                         ["bit balling or a harder layer", "WOB too high for the formation"],
                         ["the supervisor tripped to the safe state", "restart with lower WOB"]),
    "LIMIT_SPP": Rule(["spp_MPa", "flow_in_Lmin"],
                      "Standpipe pressure reached {spp_MPa_max} MPa at {flow_in_Lmin_before} L/min.",
                      ["flow too high", "plugged nozzle or packed-off annulus"],
                      ["the supervisor tripped to the safe state", "check nozzles / reduce flow"]),
    "LIMIT_FLOW_IN": Rule(["flow_in_Lmin", "flow_sp_Lmin", "rop_mh"],
                          "Flow in stayed at {flow_in_Lmin_min} L/min while drilling, below the hole-cleaning "
                          "minimum.",
                          ["pump set-point too low", "pump ramp after a restart"],
                          ["raise flow above Q_min or stop drilling"]),
    "INTERLOCK": Rule(["flow_in_Lmin", "flow_sp_Lmin"],
                      "Drilling was held by the circulation interlock: flow in was {flow_in_Lmin_at} L/min, "
                      "below the hole-cleaning minimum, while the pumps ramped to {flow_sp_Lmin_at} L/min.",
                      ["pumps still ramping after start-up or a reset"],
                      ["none: drilling starts automatically once flow in stays above Q_min"],
                      lookahead_s=30.0),
    "LINK_LOST": Rule(["link_age_s", "rtt_ms"],
                      "The OPC UA server stopped answering; the silence reached {link_age_s_max} s "
                      "(largest round trip around it: {rtt_ms_max} ms).",
                      ["simulator stopped or restarted", "network failure"],
                      ["the loop keeps logging and reconnects; the operator releases the safe state"],
                      lookahead_s=120.0),
    "LINK_RESTORED": Rule(["link_age_s", "rtt_ms"],
                          "The OPC UA link came back after a silence of {link_age_s_max} s; signals were "
                          "rediscovered and the safe state rewritten.",
                          ["server available again"],
                          ["the safe state stays latched: the operator checks the rig and releases it"]),
    "TRIP": Rule(["wob_sp_kN", "rpm_sp", "torque_kNm", "spp_MPa", "flow_in_Lmin"],
                 "The supervisor tripped to the safe state (WOB {wob_sp_kN_max} kN and {rpm_sp_max} rev/min "
                 "at most in the window before).",
                 ["see the events logged together with the trip"],
                 ["find the cause before the operator releases the safe state"]),
    "LINK_SLOW": Rule(["rtt_ms", "link_age_s"],
                      "The OPC UA round trip reached {rtt_ms_max} ms.",
                      ["server or network overloaded"], ["watch for LINK_LOST"]),
}
DEFAULT_RULE = Rule(["state", "wob_sp_kN", "rpm_sp", "torque_kNm"], "Event logged by the control loop.")


# ---------- CSV helpers ----------
def load_rows(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _t(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def window_stats(rows: list[dict], column: str, t0: float, t1: float) -> dict:
    values = [(r, x) for r in rows if t0 <= _t(r["time_utc"]) <= t1 and (x := _num(r.get(column))) is not None]
    if not values:
        return {"min": None, "max": None, "mean": None, "samples": 0, "min_row": None, "max_row": None}
    lo = min(values, key=lambda p: p[1])
    hi = max(values, key=lambda p: p[1])
    return {"min": lo[1], "max": hi[1], "mean": sum(x for _, x in values) / len(values),
            "samples": len(values), "min_row": lo[0], "max_row": hi[0]}


def occurrences(rows: list[dict], name: str) -> list[int]:
    """Row index of each onset of `name` in the event column (present now, absent in the previous row)."""
    out, prev = [], False
    for i, r in enumerate(rows):
        now = name in (r.get("event") or "").split("|")
        if now and not prev:
            out.append(i)
        prev = now
    return out


def _levels(cfg: dict) -> dict[str, str]:
    am = cfg.get("alarm_manager", {})
    return {n: lv.upper() for lv in ("info", "warning", "critical") for n in am.get(lv, [])}


def _r(x: float | None, nd: int = 2):
    return None if x is None else round(x, nd)


# ---------- the explainer ----------
def explain_event(rows: list[dict], index: int, name: str, cfg: dict | None = None,
                  window_s: float = 30.0, csv_name: str = "") -> dict:
    """Explain the event `name` logged at rows[index]."""
    t_start = time.perf_counter()
    cfg = cfg or {}
    row = rows[index]
    rule = RULES.get(name, DEFAULT_RULE)
    t_ev = _t(row["time_utc"])
    lo_i = next((i for i in range(index + 1) if _t(rows[i]["time_utc"]) >= t_ev - window_s), index)
    hi_i = max((i for i in range(index, len(rows)) if _t(rows[i]["time_utc"]) <= t_ev + rule.lookahead_s),
               default=index)
    win = [rows[lo_i]["time_utc"], rows[hi_i]["time_utc"]]
    columns = [c for c in rule.columns if c in row]

    evidence, statistics, ns = [], [], {}
    for col in columns:
        st = window_stats(rows, col, _t(win[0]), _t(win[1]))
        at = _num(row.get(col))
        ns[f"{col}_at"] = _r(at)
        if at is not None:
            evidence.append({"column": col, "time_utc": row["time_utc"], "value": at, "role": "at_event"})
        elif row.get(col):
            evidence.append({"column": col, "time_utc": row["time_utc"], "value": row[col], "role": "at_event"})
        prev = rows[index - 1] if index > 0 else None
        before = _num(prev.get(col)) if prev else None
        ns[f"{col}_before"] = _r(before)               # set-points at the trip row are already the safe ones
        if before is not None:
            evidence.append({"column": col, "time_utc": prev["time_utc"], "value": before, "role": "before_event"})
        for stat in ("min", "max", "mean"):
            ns[f"{col}_{stat}"] = _r(st[stat])
            statistics.append({"column": col, "stat": stat, "window": list(win), "value": _r(st[stat], 6),
                               "samples": st["samples"]})
        for stat in ("max", "min"):
            r = st[f"{stat}_row"]
            if r is not None and r is not row:
                evidence.append({"column": col, "time_utc": r["time_utc"], "value": _num(r[col]), "role": f"window_{stat}"})

    if ns.get("flow_out_Lmin_max") is not None and ns.get("flow_in_Lmin_at") is not None:
        ns["gain"] = _r(ns["flow_out_Lmin_max"] - ns["flow_in_Lmin_at"], 0)
    if ns.get("flow_out_Lmin_min") is not None and ns.get("flow_in_Lmin_at") is not None:
        ns["loss"] = _r(ns["flow_in_Lmin_at"] - ns["flow_out_Lmin_min"], 0)
    try:
        summary = rule.summary.format_map({k: ("n/a" if v is None else v) for k, v in ns.items()})
    except KeyError:                                   # a channel of the rule is not in this CSV
        summary = f"{name} logged; not all the channels needed to explain it are in this CSV."

    state_before = rig_state(rows[index - 1]) if index > 0 else rig_state(row)   # first row: no earlier state
    state_after = rig_state(rows[index + 1]) if index + 1 < len(rows) else rig_state(row)
    co_events = [e for e in (row.get("event") or "").split("|") if e and e != name]
    explanation = f"{name} at {row['time_utc']} while {state_before}. {summary}"
    if co_events:
        explanation += f" Logged together with: {', '.join(co_events)}."
    if row.get("state") == "SAFE":
        explanation += " The supervisor was in the safe state at that moment."

    return {
        "schema_version": SCHEMA_VERSION,
        "engine": ENGINE,
        "event": {"name": name, "level": _levels(cfg).get(name, "INFO"), "time_utc": row["time_utc"], "row_index": index},
        "rig_state": {"before": state_before, "at": rig_state(row), "after": state_after},
        "context": describe(row),
        "evidence": evidence,
        "statistics": statistics,
        "explanation": explanation,
        "likely_causes": list(rule.causes),
        "recommended_actions": list(rule.actions),
        "grounding": {"csv": csv_name, "time_range": list(win), "columns": columns},
        "inference_ms": round((time.perf_counter() - t_start) * 1000.0, 3),
    }


def explain_all(rows: list[dict], cfg: dict | None = None, window_s: float = 30.0,
                csv_name: str = "", limit: int = 50) -> list[dict]:
    """Explain the onset of every event in the run (in time order), up to `limit`."""
    names = sorted({e for r in rows for e in (r.get("event") or "").split("|") if e})
    onsets = sorted((i, n) for n in names for i in occurrences(rows, n))
    return [explain_event(rows, i, n, cfg, window_s, csv_name) for i, n in onsets[:limit]]


# ---------- checks ----------
def validate(doc: dict) -> None:
    """Raise jsonschema.ValidationError if `doc` does not follow the schema."""
    import jsonschema

    jsonschema.validate(doc, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def verify_grounding(doc: dict, rows: list[dict], tol: float = 1e-6) -> list[str]:
    """Check every number of `doc` against the CSV. Returns the problems found (empty = grounded)."""
    problems = []
    by_time: dict[str, list[dict]] = {}
    for r in rows:
        by_time.setdefault(r["time_utc"], []).append(r)
    t_first, t_last = _t(rows[0]["time_utc"]), _t(rows[-1]["time_utc"])
    for t in doc["grounding"]["time_range"]:
        if not t_first <= _t(t) <= t_last:
            problems.append(f"time {t} outside the CSV")
    ev = doc["event"]
    if rows[ev["row_index"]]["time_utc"] != ev["time_utc"] or ev["name"] not in rows[ev["row_index"]].get("event", ""):
        problems.append(f"event {ev['name']} is not logged at row {ev['row_index']} / {ev['time_utc']}")
    for item in doc["evidence"]:
        cells = [r[item["column"]] for r in by_time.get(item["time_utc"], []) if item["column"] in r]
        if not cells:
            problems.append(f"evidence {item['column']}@{item['time_utc']}: no such cell")
        elif not any(_same(cell, item["value"], tol) for cell in cells):
            problems.append(f"evidence {item['column']}@{item['time_utc']}: {item['value']!r} but the CSV has {cells[0]!r}")
    for s in doc["statistics"]:
        st = window_stats(rows, s["column"], _t(s["window"][0]), _t(s["window"][1]))
        want = st[s["stat"]]
        if st["samples"] != s["samples"] or (want is None) != (s["value"] is None) or (
                want is not None and abs(want - s["value"]) > 1e-5 * max(1.0, abs(want))):
            problems.append(f"statistic {s['stat']}({s['column']}) = {s['value']} but the CSV gives {want}")
    return problems


def _same(cell: str, value, tol: float) -> bool:
    x = _num(cell)
    if isinstance(value, (int, float)) and x is not None:
        return abs(x - value) <= tol * max(1.0, abs(x))
    return cell == value


def main(argv: list[str] | None = None) -> list[dict]:
    ap = argparse.ArgumentParser(description="Explain-This-Event from the run CSV (read-only)")
    ap.add_argument("--csv", default="runs/drilling_timeseries.csv")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--event", help="event name, e.g. STICK_SLIP")
    ap.add_argument("--occurrence", type=int, default=0, help="which onset of --event (0 = first)")
    ap.add_argument("--all", action="store_true", help="explain the onset of every event")
    ap.add_argument("--window", type=float, default=30.0, help="look-back window in seconds")
    ap.add_argument("--out", help="write the JSON here (default: print)")
    args = ap.parse_args(argv)

    rows = load_rows(args.csv)
    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    name = Path(args.csv).name
    if args.all or not args.event:
        docs = explain_all(rows, cfg, args.window, name)
    else:
        idx = occurrences(rows, args.event)
        if args.occurrence >= len(idx):
            raise SystemExit(f"{args.event}: {len(idx)} occurrence(s) in {args.csv}")
        docs = [explain_event(rows, idx[args.occurrence], args.event, cfg, args.window, name)]
    for d in docs:
        validate(d)
        problems = verify_grounding(d, rows)
        if problems:
            raise SystemExit(f"not grounded: {problems}")
    text = json.dumps(docs, indent=2, ensure_ascii=False)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"{len(docs)} event(s) explained -> {args.out}")
    else:
        print(text)
    return docs


if __name__ == "__main__":
    main()
