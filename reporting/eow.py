"""End-of-Well (EOW) report from the run CSV.

Everything is recomputed from the CSV that main.py writes (the same file the
judges receive), so the report cannot disagree with the log:

  - CSV integrity: UTC ISO-8601 with milliseconds and Z, monotonic time,
    sampling rate >= 1 Hz (guidelines §7.2), expected columns present;
  - KPIs: footage, drilling time, average ROP, time in AUTO vs SAFE;
  - safe-state trips with the events that caused them;
  - alarm chronology (episodes from the `alarms` column, levels from config);
  - maxima vs. the limits in config/config.yaml (with margin);
  - MSE vs. CCS per formation layer (Teale efficiency = CCS / MSE);
  - OPC UA link: probe round trip and time with the link down.

Outputs (default runs/eow/): eow_report.md, eow_summary.json and the run
telemetry figure.

    python -m reporting.eow --csv runs/drilling_timeseries.csv --out runs/eow
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
from datetime import datetime
from itertools import pairwise
from pathlib import Path

from logging_csv.writer import COLUMNS
from safety.alarm_manager import LEVELS, AlarmManager

ISO_Z_MS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


# ---------- reading ----------
def load_rows(path: str | Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def num(row: dict, col: str) -> float | None:
    v = row.get(col)
    if v in (None, ""):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _durations(rows: list[dict]) -> list[float]:
    """Seconds each row represents: time to the next row (the last one gets the median)."""
    t = [parse_time(r["time_utc"]).timestamp() for r in rows]
    d = [max(0.0, b - a) for a, b in pairwise(t)]
    return d + [statistics.median(d) if d else 0.0]


def _stats(values: list[float]) -> dict | None:
    if not values:
        return None
    s = sorted(values)
    return {"mean": round(statistics.fmean(s), 3), "p95": round(s[min(len(s) - 1, int(0.95 * len(s)))], 3),
            "max": round(s[-1], 3)}


# ---------- checks ----------
def check_integrity(rows: list[dict], max_gap_s: float = 1.0, tolerance_s: float = 0.05) -> dict:
    """Format and sampling checks. `ok` needs: valid timestamps, monotonic time, all expected
    columns and a mean rate >= 1 / (max_gap_s + tolerance_s) (1 Hz with the default 50 ms jitter).

    Single gaps above `max_gap_s + tolerance_s` are reported (a slow cycle), but
    do not fail the check on their own.
    """
    bad = [i for i, r in enumerate(rows) if not ISO_Z_MS.match(r.get("time_utc", ""))]
    missing_cols = [c for c in COLUMNS if rows and c not in rows[0]]
    out = {"rows": len(rows), "bad_timestamps": len(bad), "missing_columns": missing_cols}
    if bad or len(rows) < 2:
        out.update(ok=False, monotonic=None, mean_rate_hz=None, max_gap_s=None, slow_gaps=None)
        return out
    t = [parse_time(r["time_utc"]).timestamp() for r in rows]
    gaps = [b - a for a, b in pairwise(t)]
    duration = t[-1] - t[0]
    rate = (len(rows) - 1) / duration if duration > 0 else 0.0
    out.update(
        monotonic=all(g > 0 for g in gaps),
        duration_s=round(duration, 3),
        mean_rate_hz=round(rate, 3),
        max_gap_s=round(max(gaps), 3),
        slow_gaps=sum(g > max_gap_s + tolerance_s for g in gaps),
    )
    out["ok"] = bool(out["monotonic"] and rate >= 1.0 / (max_gap_s + tolerance_s) and not missing_cols)
    return out


# ---------- summary ----------
def alarm_episodes(rows: list[dict], manager: AlarmManager) -> list[dict]:
    """Alarm episodes from the `alarms` column (the set of active alarms per row)."""
    episodes, open_ = [], {}
    prev: set[str] = set()
    for r in rows:
        now = set(filter(None, (r.get("alarms") or "").split("|")))
        for name in sorted(now - prev):
            open_[name] = {"name": name, "level": manager.level_of(name), "raised_utc": r["time_utc"], "cleared_utc": None}
            episodes.append(open_[name])
        for name in sorted(prev - now):
            open_.pop(name)["cleared_utc"] = r["time_utc"]
        prev = now
    for e in episodes:
        end = e["cleared_utc"] or rows[-1]["time_utc"]
        e["duration_s"] = round((parse_time(end) - parse_time(e["raised_utc"])).total_seconds(), 3)
    return episodes


def trips(rows: list[dict]) -> list[dict]:
    out, prev = [], None
    for r in rows:
        if r["state"] == "SAFE" and prev == "AUTO":
            out.append({"time_utc": r["time_utc"], "events": r.get("event", ""), "bit_depth_m": num(r, "bit_depth_m")})
        prev = r["state"]
    return out


def _limit(value: float | None, limit: float | None, kind: str = "max") -> dict:
    if value is None or limit is None:
        return {"value": value, "limit": limit, "within": None, "margin_pct": None}
    within = value <= limit if kind == "max" else value >= limit
    margin = (limit - value) / limit * 100 if kind == "max" else (value - limit) / limit * 100
    return {"value": round(value, 3), "limit": limit, "kind": kind, "within": within, "margin_pct": round(margin, 1)}


def summarize(rows: list[dict], cfg: dict) -> dict:
    if not rows:
        raise ValueError("the CSV has no rows")
    dur = _durations(rows)
    auto = [r["state"] == "AUTO" for r in rows]
    drilling = [a and (num(r, "rop_mh") or 0) > 0.1 for a, r in zip(auto, rows, strict=True)]
    depths = [num(r, "hole_depth_m") or num(r, "bit_depth_m") for r in rows]
    depths = [d for d in depths if d is not None]
    footage = (max(depths) - depths[0]) if depths else 0.0
    drill_s = sum(d for d, k in zip(dur, drilling, strict=True) if k)

    def col(name, mask=None):
        return [v for i, r in enumerate(rows) if (mask is None or mask[i]) and (v := num(r, name)) is not None]

    ml, lim = cfg.get("measurement_limits", {}), cfg.get("limits", {})
    torque, spp = col("torque_kNm"), col("spp_MPa")
    flow_drilling = col("flow_in_Lmin", drilling)
    ssi = col("ssi")
    limits = {
        "torque_kNm": _limit(max(torque, default=None), ml.get("torque", {}).get("max")),
        "spp_MPa": _limit(max(spp, default=None), ml.get("spp", {}).get("max")),
        "wob_sp_kN": _limit(max(col("wob_sp_kN"), default=None), lim.get("wob_sp", {}).get("max")),
        "rpm_sp": _limit(max(col("rpm_sp"), default=None), lim.get("rpm_sp", {}).get("max")),
        "flow_sp_Lmin": _limit(max(col("flow_sp_Lmin"), default=None), lim.get("flow_sp", {}).get("max")),
        "flow_in_Lmin (drilling, min)": _limit(min(flow_drilling, default=None), ml.get("flow_in", {}).get("min"), "min"),
        "ssi": _limit(max(ssi, default=None), cfg.get("alarms", {}).get("ssi_warning")),
    }

    layers = {}
    for r, k in zip(rows, drilling, strict=True):
        lid = r.get("layer") or ""
        if not lid:
            continue
        L = layers.setdefault(lid, {"rows": 0, "depths": [], "mse": [], "ccs": [], "rop": []})
        L["rows"] += 1
        if (d := num(r, "bit_depth_m")) is not None:
            L["depths"].append(d)
        if (v := num(r, "ccs_MPa")) is not None:
            L["ccs"].append(v)
        if k:
            if (v := num(r, "mse_MPa")) is not None:
                L["mse"].append(v)
            if (v := num(r, "rop_mh")) is not None:
                L["rop"].append(v)
    by_layer = {}
    for lid, L in sorted(layers.items()):
        mse = statistics.fmean(L["mse"]) if L["mse"] else None
        ccs = statistics.fmean(L["ccs"]) if L["ccs"] else None
        by_layer[lid] = {
            "rows": L["rows"],
            "depth_m": [round(min(L["depths"]), 2), round(max(L["depths"]), 2)] if L["depths"] else None,
            "mean_ccs_MPa": round(ccs, 2) if ccs is not None else None,
            "mean_mse_MPa": round(mse, 2) if mse is not None else None,
            "efficiency_ccs_over_mse": round(ccs / mse, 3) if mse and ccs else None,
            "mean_rop_mh": round(statistics.fmean(L["rop"]), 2) if L["rop"] else None,
        }

    manager = AlarmManager.from_config(cfg)
    episodes = alarm_episodes(rows, manager)
    link_down = [("LINK_LOST" in (r.get("event") or "")) for r in rows]
    return {
        "start_utc": rows[0]["time_utc"], "end_utc": rows[-1]["time_utc"],
        "duration_s": round(sum(dur), 3),
        "depth": {"start_m": round(depths[0], 3) if depths else None, "end_m": round(max(depths), 3) if depths else None,
                  "footage_m": round(footage, 3)},
        "time": {"auto_s": round(sum(d for d, a in zip(dur, auto, strict=True) if a), 3),
                 "safe_s": round(sum(d for d, a in zip(dur, auto, strict=True) if not a), 3),
                 "drilling_s": round(drill_s, 3)},
        "rop": {"average_mh": round(footage / (drill_s / 3600), 3) if drill_s > 0 else None,
                "mean_while_drilling_mh": round(statistics.fmean(col("rop_mh", drilling)), 3) if any(drilling) else None},
        "trips": trips(rows),
        "alarms": {"episodes": episodes,
                   "count_by_level": {lv: sum(e["level"] == lv for e in episodes) for lv in LEVELS}},
        "limits": limits,
        "by_layer": by_layer,
        "link": {"rtt_ms": _stats(col("rtt_ms")), "read_ms": _stats(col("read_ms")),
                 "max_link_age_s": max(col("link_age_s"), default=None),
                 "down_s": round(sum(d for d, k in zip(dur, link_down, strict=True) if k), 3)},
    }


# ---------- rendering ----------
def _v(x, unit: str = "") -> str:
    if x is None:
        return "–"
    if isinstance(x, bool):
        return "yes" if x else "no"
    return f"{x:g}{unit}" if isinstance(x, (int, float)) else str(x)


def render_markdown(summary: dict, integrity: dict, figure: str | None = None) -> str:
    s, i = summary, integrity
    stamps = "yes" if not i["bad_timestamps"] else f"{i['bad_timestamps']} invalid"
    L = [
        "# End-of-Well report",
        "",
        f"Run {s['start_utc']} → {s['end_utc']} ({s['duration_s']:.0f} s). Generated from the run CSV by `reporting/eow.py`.",
        "",
        "## CSV integrity",
        "",
        f"- Result: **{'PASS' if i['ok'] else 'FAIL'}** — {i['rows']} rows, mean rate {_v(i.get('mean_rate_hz'), ' Hz')}, "
        f"max gap {_v(i.get('max_gap_s'), ' s')} ({_v(i.get('slow_gaps'))} slow cycles)",
        f"- Timestamps UTC ISO-8601 with ms and Z: {stamps}; "
        f"monotonic: {_v(i.get('monotonic'))}; missing columns: {', '.join(i['missing_columns']) or 'none'}",
        "",
        "## KPIs",
        "",
        "| KPI | Value |", "|---|---|",
        f"| Depth start → end | {_v(s['depth']['start_m'], ' m')} → {_v(s['depth']['end_m'], ' m')} |",
        f"| Footage | {_v(s['depth']['footage_m'], ' m')} |",
        f"| Drilling time | {_v(s['time']['drilling_s'], ' s')} |",
        f"| Average ROP (footage / drilling time) | {_v(s['rop']['average_mh'], ' m/h')} |",
        f"| Time in AUTO / SAFE | {_v(s['time']['auto_s'], ' s')} / {_v(s['time']['safe_s'], ' s')} |",
        f"| Safe-state trips | {len(s['trips'])} |",
        f"| Alarm episodes (CRITICAL / WARNING / INFO) | {s['alarms']['count_by_level']['CRITICAL']} / "
        f"{s['alarms']['count_by_level']['WARNING']} / {s['alarms']['count_by_level']['INFO']} |",
        "",
        "## Safe-state trips",
        "",
    ]
    L += [f"- {t['time_utc']} at {_v(t['bit_depth_m'], ' m')}: {t['events'] or '(no event logged)'}"
          for t in s["trips"]] or ["None."]
    L += ["", "## Alarm chronology", ""]
    if s["alarms"]["episodes"]:
        L += ["| Raised (UTC) | Cleared (UTC) | Alarm | Level | Duration |", "|---|---|---|---|---|"]
        L += [f"| {e['raised_utc']} | {e['cleared_utc'] or 'active at end'} | {e['name']} | {e['level']} "
              f"| {e['duration_s']:g} s |" for e in s["alarms"]["episodes"]]
    else:
        L.append("No alarms.")
    L += ["", "## Maxima vs. limits", "", "| Signal | Value | Limit | Margin | Within |", "|---|---|---|---|---|"]
    for name, x in s["limits"].items():
        ok = {True: "yes", False: "**NO**", None: "–"}[x["within"]]
        L.append(f"| {name} | {_v(x['value'])} | {_v(x['limit'])} | {_v(x['margin_pct'], ' %')} | {ok} |")
    L += ["", "## MSE vs. CCS by layer", "",
          "| Layer | Depth [m] | CCS [MPa] | MSE [MPa] | Efficiency CCS/MSE | ROP [m/h] |", "|---|---|---|---|---|---|"]
    for lid, x in s["by_layer"].items():
        depth = f"{x['depth_m'][0]:g}–{x['depth_m'][1]:g}" if x["depth_m"] else "–"
        L.append(f"| {lid} | {depth} | {_v(x['mean_ccs_MPa'])} | {_v(x['mean_mse_MPa'])} | "
                 f"{_v(x['efficiency_ccs_over_mse'])} | {_v(x['mean_rop_mh'])} |")
    lk = s["link"]
    rtt = lk["rtt_ms"] or {}
    L += ["", "## OPC UA link", "",
          f"- Probe round trip: mean {_v(rtt.get('mean'), ' ms')}, p95 {_v(rtt.get('p95'), ' ms')}, "
          f"max {_v(rtt.get('max'), ' ms')}",
          f"- Longest silence: {_v(lk['max_link_age_s'], ' s')}; time with the link down: {_v(lk['down_s'], ' s')}"]
    if figure:
        L += ["", "## Telemetry", "", f"![Run telemetry]({figure})"]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> dict:
    from main import load_config

    ap = argparse.ArgumentParser(description="End-of-Well report from the run CSV")
    ap.add_argument("--csv", default="runs/drilling_timeseries.csv")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--out", default="runs/eow")
    ap.add_argument("--no-figure", action="store_true")
    ap.add_argument("--strict", action="store_true", help="exit 1 if the CSV integrity check fails (CI)")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    rows = load_rows(args.csv)
    integrity = check_integrity(rows, max_gap_s=max(1.0, float(cfg.get("loop_period_s", 1.0))))
    summary = summarize(rows, cfg)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    figure = None
    if not args.no_figure:
        from docs.figures.make_figures import fig_run
        figure = fig_run(Path(args.csv), cfg, out).name
    (out / "eow_summary.json").write_text(json.dumps({"integrity": integrity, **summary}, indent=2), encoding="utf-8")
    (out / "eow_report.md").write_text(render_markdown(summary, integrity, figure), encoding="utf-8")
    print(f"EOW report: {out / 'eow_report.md'}  (integrity {'PASS' if integrity['ok'] else 'FAIL'})")
    if args.strict and not integrity["ok"]:
        sys.exit("CSV integrity check failed: " + json.dumps(integrity))
    return {"integrity": integrity, **summary}


if __name__ == "__main__":
    main()
