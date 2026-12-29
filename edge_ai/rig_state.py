"""Rule-based rig-state classification and one-line text description of a CSV row.

The rig state is what a driller would say the rig is doing; the Edge-AI layer
uses it as context ("the kick alarm came while DRILLING at 1253 m in layer 1").
"""
from __future__ import annotations

ROP_DRILLING_MH = 0.1      # below this the bit is not making hole
CIRCULATING_LMIN = 100.0


def _f(row: dict, col: str) -> float | None:
    v = row.get(col)
    try:
        return None if v in (None, "") else float(v)
    except ValueError:
        return None


def rig_state(row: dict) -> str:
    if "LINK_LOST" in (row.get("event") or ""):
        return "LINK_DOWN"
    if row.get("state") == "SAFE":
        return "SAFE_STATE"
    if row.get("mode") in ("SURVEYING", "CONNECTION", "SLIDING_DRILLING"):
        return row["mode"]                 # logged by control/modes.py
    rop, wob, rpm, flow = (_f(row, c) for c in ("rop_mh", "wob_sp_kN", "rpm_sp", "flow_in_Lmin"))
    if rop is None and rpm is None and flow is None:
        return "UNKNOWN"
    if (rop or 0) > ROP_DRILLING_MH and (wob or 0) > 0 and (rpm or 0) > 0:
        return "DRILLING"
    if (rpm or 0) > 0:
        return "ROTATING_OFF_BOTTOM"
    if (flow or 0) > CIRCULATING_LMIN:
        return "CIRCULATING"
    return "STATIC"


def describe(row: dict) -> str:
    """One line a person (or a language model) can read: state, depth, layer and the main channels."""
    parts = []
    for col, label, unit, nd in [
        ("wob_sp_kN", "WOB", "kN", 1), ("rpm_sp", "RPM", "rev/min", 0), ("torque_kNm", "torque", "kN·m", 1),
        ("rop_mh", "ROP", "m/h", 1), ("flow_in_Lmin", "flow in", "L/min", 0), ("flow_out_Lmin", "flow out", "L/min", 0),
        ("spp_MPa", "SPP", "MPa", 2), ("ecd_kgm3", "ECD", "kg/m³", 0), ("ssi", "SSI", "", 2),
    ]:
        v = _f(row, col)
        if v is not None:
            parts.append(f"{label} {v:.{nd}f}{(' ' + unit) if unit else ''}")
    depth = _f(row, "bit_depth_m")
    where = f" at {depth:.2f} m" if depth is not None else ""
    layer = f" (layer {row['layer']})" if row.get("layer") else ""
    alarms = f"; active alarms: {row['alarms'].replace('|', ', ')}" if row.get("alarms") else ""
    return f"{row.get('time_utc', '?')}: {rig_state(row)}{where}{layer}: " + ", ".join(parts) + alarms
