"""Drilling loop on the OpenLab API, aligned with main.py.

It uses the same pieces as the real system, so what is learned here carries over:

  - limits, measurement limits, safe state and watchdog from config/config.yaml
    (SafetySupervisor.from_config), not numbers of its own;
  - the same Interpreter (flow balance, stick-slip, layer, CCS, MSE), alarm
    manager and CSV row (main.csv_row), so the CSV works with reporting.eow
    and edge_ai.explain;
  - the same operating-mode machine (control/modes.py): approach while tagging
    bottom, then rotary drilling, surveys every survey interval;
  - every set-point goes through the supervisor, tagging bottom included.

Differences with main.py, because OpenLab is a stepped simulator reached over HTTP:

  - time is SIMULATED time: one sim.step() = 1 s. The supervisor's clock (rate
    limits, watchdog) and the CSV timestamps follow it, so a slow HTTP step
    does not distort ramps or the 1 Hz log;
  - there is no bit-RPM result in OpenLab: stick-slip uses the surface-torque
    oscillation fallback;
  - the ECD-window check (geopressure) is OFF by default: the pore and fracture
    gradients in config/well_gsj.yaml belong to the GSJ synthetic well, not
    necessarily to the OpenLab configuration. Turn it on only if the OpenLab
    case was built with the same well;
  - TopOfStringVelocity (lowering the string) is not a supervised set-point: it
    is set to TAG_VELOCITY while drilling is enabled and to 0 otherwise.

This module does not import `openlab`: it receives a simulation object, so the
tests drive it with a fake simulator and no credentials.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from control.example import SimpleController
from control.modes import ModeManager
from data import units as u
from logging_csv.writer import RunLogger
from main import SUPERVISOR_EVENTS, Interpretation, Interpreter, csv_row
from models.well import DEFAULT_PATH, WellModel
from safety.alarm_manager import AlarmManager
from safety.supervisor import SafetySupervisor

TAG_VELOCITY = 0.5            # m/s while drilling is enabled (official "WOB Auto Driller" tutorial)
TAG_OFFSET_M = 0.2            # bit within this distance of bottom = on bottom
TAG_TIMEOUT_S = 300
SAFE_TAIL_S = 10              # after a trip, keep logging this long, then stop (saves trial-account steps)
TAGGING_PROPOSAL = {"flow_sp": 1800.0, "rpm_sp": 60.0, "wob_sp": 5.0, "drill_enable": 1}

# role -> (OpenLab result tag, conversion to project units). SI in OpenLab.
RESULTS = {
    "bit_depth": ("BitDepth", float),
    "hole_depth": ("TD", float),
    "spp": ("SPP", u.pa_to_mpa),
    "torque": ("SurfaceTorque", u.nm_to_knm),
    "rop": ("InstantaneousROP", u.ms_to_mh),
    "hookload": ("HookLoad", u.n_to_kn),
    "flow_in": ("FlowRateIn", u.m3s_to_lpm),
    "flow_out": ("FlowRateOut", u.m3s_to_lpm),
    "wob": ("WOB", u.n_to_kn),                 # downhole WOB
    "rpm": ("SurfaceRPM", u.revs_to_rpm),
    "ecd": ("DownholeECD", float),             # kg/m³ (SI) — to confirm on the first run
}


class SimClock:
    """Simulated seconds, for the supervisor (rate limits and watchdog)."""

    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def apply(sim, sp: dict) -> None:
    """Write AUTHORIZED set-points (kN, rev/min, L/min) to OpenLab (SI)."""
    sim.setpoints.FlowRateIn = u.lpm_to_m3s(sp["flow_sp"])
    sim.setpoints.SurfaceRPM = u.rpm_to_revs(sp["rpm_sp"])
    sim.setpoints.DesiredWOB = u.kn_to_n(sp["wob_sp"])
    sim.setpoints.WOBAutoDriller = bool(sp["drill_enable"])
    sim.setpoints.TopOfStringVelocity = TAG_VELOCITY if sp["drill_enable"] else 0.0


def read(sim, t: int) -> dict:
    """Results of step t in project units (roles as in config/config.yaml)."""
    sim.get_results(t, [tag for tag, _ in RESULTS.values()])   # a new list: openlab appends to it
    out = {}
    for role, (tag, conv) in RESULTS.items():
        series = getattr(sim.results, tag, None) or {}
        if t in series and series[t] is not None:
            out[role] = conv(series[t])
    return out


def run(sim, bottom_m: float, cfg: dict, seconds: int = 120, csv_path: str = "runs/openlab_sandbox.csv",
        wob_target_kN: float = 25.0, geopressure: bool = False, start_utc: datetime | None = None,
        echo=print) -> SafetySupervisor:
    """Tag bottom, then drill for `seconds` simulated seconds. Always ends writing the safe state."""
    cfg = copy.deepcopy(cfg)
    cfg["loop_period_s"] = 1.0                         # one OpenLab step
    clock = SimClock()
    sup = SafetySupervisor.from_config(cfg, clock=clock)
    well = WellModel.from_yaml(cfg.get("well_model", DEFAULT_PATH))
    interp = Interpreter(cfg, well)
    alarms = AlarmManager.from_config(cfg)
    ctrl = SimpleController(wob_target_kN=wob_target_kN, wob_kN=5.0, flow_Lmin=TAGGING_PROPOSAL["flow_sp"])
    modes = ModeManager.from_config(cfg)
    modes.approach = {k: v for k, v in TAGGING_PROPOSAL.items() if k != "drill_enable"}
    modes.tag_offset_m = TAG_OFFSET_M
    start_utc = start_utc or datetime.now(timezone.utc)
    t, seen, phase, safe_since, drilled = 0, 0, "tagging", None, 0
    sent = dict(sup.safe_setpoints)

    def stamp() -> str:
        return (start_utc + timedelta(seconds=t)).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    try:
        apply(sim, sent)                                # start from the safe state
        sup.reset("sandbox start (operator)")
        seen = len(sup.events)
        with RunLogger(csv_path) as log:
            for _ in range(TAG_TIMEOUT_S + seconds):
                t += 1
                clock.t = float(t)
                sim.step(t)
                m = read(sim, t)                                              # OBSERVE
                sup.heartbeat()
                events: list[str] = []
                it = Interpretation()
                if {"flow_in", "flow_out", "torque", "bit_depth"} <= m.keys():
                    seen_m = m if geopressure else {k: v for k, v in m.items() if k != "ecd"}
                    it = interp.step(seen_m, sent, 1.0)                       # INTERPRET
                    if it.trip_reason:
                        sup.trip(it.trip_reason)
                    it.events += [f"LIMIT_{n.upper()}" for n in sup.check_measurements(m, 1.0)]
                else:
                    sup.trip(f"missing OpenLab results at t={t}: {sorted(set(RESULTS) - m.keys())}")

                if phase == "tagging" and m.get("bit_depth", 0.0) >= bottom_m - TAG_OFFSET_M:
                    phase = "drilling"
                    events.append("ON_BOTTOM")
                    echo(f"t={t}s: bit on bottom ({m['bit_depth']:.2f} m)")
                # Bottom is the reference depth given by the caller (TD may lag in OpenLab).
                modes.update(safe=sup.safe_state, m={**m, "hole_depth": bottom_m}, sent=sent,
                             drill_released=sup.drill_released, stick_slip=it.stick_slip, dt=1.0)
                proposed = modes.proposal(ctrl.propose(stick_slip=it.stick_slip) if modes.drilling else None, sent)
                sent = sup.authorize(proposed)                                # AUTHORIZE
                apply(sim, sent)                                              # ACT (next step)
                if t == 1:
                    echo(f"active set-points: {sim.current_setpoints()}")     # check the names were applied

                events = it.events + events + [e.kind for e in sup.events[seen:] if e.kind in SUPERVISOR_EVENTS]
                seen = len(sup.events)
                for change, name, level in alarms.update(events, 1.0, stamp()):
                    echo(f"t={t}s alarm {change} {name} ({level})")
                log.write(csv_row(m, sent, it, sup, events, alarms, mode=modes.mode), time_utc=stamp())   # LOG
                if t % 10 == 0:
                    echo(f"t={t:4d}s {modes.mode:16s} | depth {m.get('bit_depth', float('nan')):8.2f} m | "
                         f"WOB sp {sent['wob_sp']:5.1f} kN | RPM sp {sent['rpm_sp']:5.1f} | "
                         f"torque {m.get('torque', float('nan')):5.2f} kN·m | ROP {m.get('rop', float('nan')):5.1f} m/h")

                if sup.safe_state:
                    safe_since = t if safe_since is None else safe_since
                    if t - safe_since >= SAFE_TAIL_S:
                        echo(f"safe state: {sup.safe_reason}")
                        break
                if phase == "tagging" and t >= TAG_TIMEOUT_S:
                    sup.trip(f"did not tag bottom within {TAG_TIMEOUT_S} s: check set-point names")
                    echo(sup.safe_reason)
                    break
                if phase == "drilling":
                    drilled += 1
                    if drilled >= seconds:
                        break
    finally:
        try:
            apply(sim, sup.safe_setpoints)              # whatever happens, finish safe
        finally:
            sim.stop()                                  # frees the slot (1 simulation at a time)
        echo("simulation stopped. Supervisor events:")
        for e in sup.events:
            echo(f"  [{e.kind}] t={e.t:.0f}s {e.detail}")
    return sup

