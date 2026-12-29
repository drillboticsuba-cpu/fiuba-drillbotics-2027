"""Main loop: Observe -> Interpret -> Decide -> Authorize -> Act -> Log.

Run against the practice server (in another terminal: python -m tests.practice_server):
    python main.py --seconds 60

Startup sequence (see docs/architecture.md):
  1. connect and discover signals via D-WIS (if a required one is missing, it does not start)
  2. write safe values (drilling off)
  3. release the safe state (in competition: operator confirmation)
  4. control loop at `loop_period_s`: operating modes (control/modes.py), supervisor,
     alarms and CSV. The controller is asked for set-points only while drilling.
On exit (end, Ctrl+C or error) the safe state is always written again.

If the OPC UA link drops (error, or server silent for longer than link.timeout_s)
the supervisor trips, the loop keeps logging at 1 Hz and reconnects in the
background (rediscover + resubscribe). On reconnection it writes the safe state
again and STAYS latched: only the operator releases it.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from control.example import SimpleController
from control.modes import ModeManager
from interface.client import LinkError, PlantInterface
from logging_csv.writer import RunLogger, utc_now_iso
from models.mechanics import bit_area_m2, mse_mpa
from models.well import DEFAULT_PATH, WellModel
from safety.alarm_manager import AlarmManager
from safety.alarms import FlowBalanceMonitor, GeopressureMonitor, StickSlipMonitor, TorqueOscillationMonitor
from safety.supervisor import SafetySupervisor


def load_config(path: str = "config/config.yaml") -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    local = Path(path).with_name("config.local.yaml")
    if local.exists():                      # local values override the repo's
        cfg.update(yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    return cfg


@dataclass
class Interpretation:
    events: list[str] = field(default_factory=list)
    trip_reason: str | None = None
    stick_slip: bool = False
    derived: dict = field(default_factory=dict)


class Interpreter:
    """INTERPRET step: turns measurements into events and derived values (layer, CCS, MSE)."""

    def __init__(self, cfg: dict, well: WellModel):
        al = cfg["alarms"]
        self.cfg = cfg
        self.well = well
        self.bit_area = bit_area_m2(well.hole_d)
        self.flow = FlowBalanceMonitor(al["flow_threshold_Lmin"], al["flow_warmup_s"], al["flow_persistence_s"])
        self.torque = TorqueOscillationMonitor(int(al["torque_window_s"]), al["torque_threshold_kNm"])
        self.geo = GeopressureMonitor(well, al["geopressure_persist_s"])
        self.set_sample_rate(None)

    def set_sample_rate(self, hz: float | None) -> None:
        """SSI window = ssi_window_s × sample rate (subscription rate, or one sample per loop cycle)."""
        al = self.cfg["alarms"]
        hz = hz or 1.0 / float(self.cfg.get("loop_period_s", 1.0))
        window = max(4, round(float(al["ssi_window_s"]) * hz))
        self.ssi = StickSlipMonitor(window, al["ssi_warning"], al["ssi_critical"])

    def step(self, m: dict, last_sent: dict, dt: float, bit_rpm_samples: list[float] | None = None) -> Interpretation:
        it = Interpretation()
        flow_alarm = self.flow.update(m["flow_in"], m["flow_out"], dt)
        if flow_alarm:
            it.events.append(flow_alarm)
            it.trip_reason = f"flow alarm: {flow_alarm}"

        if "bit_rpm" in m:                                    # SSI needs downhole RPM
            surface = last_sent.get("rpm_sp", 0.0)
            ssi_events = {self.ssi.update(x, surface) for x in (bit_rpm_samples or [m["bit_rpm"]])}
            ssi_event = next((e for e in ("STICK_SLIP", "SSI_WARNING") if e in ssi_events), None)
            it.stick_slip = ssi_event == "STICK_SLIP"
            if ssi_event:
                it.events.append(ssi_event)
        elif self.torque.update(m["torque"]):                 # fallback: surface torque oscillation
            it.stick_slip = True
            it.events.append("STICK_SLIP")

        # Bit depth is MD; formation and pressures are by TVD (reference trajectory, report B.3.1,
        # until the server publishes TVD or surveys are integrated).
        ecd = m.get("ecd")
        tvd = self.well.tvd_at_md(m["bit_depth"])
        if ecd is not None:
            geo_event = self.geo.update(tvd, ecd, dt)
            if geo_event:
                it.events.append(geo_event)
                it.trip_reason = it.trip_reason or f"geopressure: {geo_event}"

        layer = self.well.layer_at(tvd)
        wob, rpm, rop = last_sent.get("wob_sp", 0), last_sent.get("rpm_sp", 0), m.get("rop") or 0
        it.derived = {
            "layer": layer.id if layer else "",
            "ccs_MPa": self.well.ccs_mpa(tvd, ecd),
            # Surface MSE: set-point WOB/RPM and surface torque (no downhole WOB/TOB signal yet).
            "mse_MPa": mse_mpa(wob, rpm, m["torque"], self.bit_area, rop) if rop > 0.1 and wob > 0 else None,
            "ssi": self.ssi.ssi if "bit_rpm" in m else None,
        }
        return it


# Supervisor event kinds that also go to the CSV event column and the alarm manager.
# (WARN is left out: its measurement limit is already reported as LIMIT_<NAME>.)
SUPERVISOR_EVENTS = {"TRIP", "RESET", "CLAMPED", "REJECTED", "INTERLOCK"}


def _r(x: float | None, nd: int = 1) -> float | None:
    return None if x is None else round(x, nd)


def csv_row(m: dict, sent: dict, it: Interpretation, sup: SafetySupervisor, events: list[str],
            alarms: AlarmManager, mode: str = "", **extra) -> dict:
    """One CSV row (columns in logging_csv/writer.py). Shared with the OpenLab sandbox."""
    return {
        "bit_depth_m": m.get("bit_depth"), "hole_depth_m": m.get("hole_depth"),
        "wob_kN": m.get("wob"), "rpm": m.get("rpm"),
        "torque_kNm": m.get("torque"), "spp_MPa": m.get("spp"),
        "flow_in_Lmin": m.get("flow_in"), "flow_out_Lmin": m.get("flow_out"),
        "rop_mh": m.get("rop"), "hookload_kN": m.get("hookload"),
        "bit_rpm": m.get("bit_rpm"), "ecd_kgm3": m.get("ecd"),
        "wob_sp_kN": sent.get("wob_sp"), "rpm_sp": sent.get("rpm_sp"),
        "flow_sp_Lmin": sent.get("flow_sp"), **it.derived,
        "state": "SAFE" if sup.safe_state else "AUTO", "mode": mode, "event": "|".join(dict.fromkeys(events)),
        "alarm_level": alarms.highest, "alarms": "|".join(sorted(alarms.active)),
        **extra,
    }


async def run(cfg: dict, seconds: float, csv_path: str | None = None) -> SafetySupervisor:
    period = float(cfg.get("loop_period_s", 1.0))
    link = cfg.get("link", {})
    reconnect_s = float(link.get("reconnect_s", 2.0))
    slow_rtt_ms = float(link.get("slow_rtt_ms", 250))
    well = WellModel.from_yaml(cfg.get("well_model", DEFAULT_PATH))
    sup = SafetySupervisor.from_config(cfg)
    interp = Interpreter(cfg, well)
    alarms = AlarmManager.from_config(cfg)
    ctrl = SimpleController()
    modes = ModeManager.from_config(cfg)
    loop = asyncio.get_running_loop()

    plant = PlantInterface(cfg)
    await plant.connect()                       # LinkError / MissingSignals: nothing has started yet
    try:
        for note in plant.notes:
            print("note:", note)
        print("signals found:", ", ".join(sorted(plant.nodes)))
        print("measurements:", f"subscription at {plant.sample_hz:g} Hz" if plant.sample_hz else "direct read")
        interp.set_sample_rate(plant.sample_hz)
        await plant.write_safe_defaults()
        sup.reset("startup verified")             # in competition: confirmed by the operator
        seen = len(sup.events)
        link_up = True
        reconnecting: asyncio.Task | None = None
        next_attempt = 0.0
        with RunLogger(csv_path or cfg["csv"]) as log:
            try:
                sent: dict[str, float] = {}
                next_t = loop.time()
                for _ in range(int(seconds / period)):
                    now = loop.time()
                    sup.heartbeat()
                    events: list[str] = []
                    m: dict[str, float] = {}
                    rtt = None

                    # ---- LINK: probe, or reconnect in the background while it is down ----
                    if link_up:
                        try:
                            rtt = await plant.probe()
                            if rtt is not None:                              # no answer: skip this cycle
                                m = await plant.read_all()                   # OBSERVE
                        except LinkError as e:
                            sup.trip(f"link lost: {e}")
                            link_up = False
                        if link_up and not sup.check_link(plant.link_age_s):
                            link_up = False                                  # silent server: start over
                        if not link_up:
                            m = {}
                    else:
                        if reconnecting is not None and reconnecting.done():
                            failed = reconnecting.cancelled() or reconnecting.exception() is not None
                            reconnecting = None
                            if not failed:
                                try:                                         # back online: still latched SAFE
                                    await plant.write_safe_defaults()
                                    interp.set_sample_rate(plant.sample_hz)
                                    link_up = True
                                    events.append("LINK_RESTORED")
                                except LinkError:
                                    pass
                            if not link_up:
                                next_attempt = now + reconnect_s
                        if reconnecting is None and not link_up and now >= next_attempt:
                            reconnecting = asyncio.create_task(plant.reconnect())
                    if not link_up:
                        events.append("LINK_LOST")
                    elif rtt is not None and rtt > slow_rtt_ms:
                        events.append("LINK_SLOW")

                    # ---- INTERPRET / DECIDE / AUTHORIZE / ACT ----
                    it = Interpretation()
                    if m:
                        it = interp.step(m, sent, period, plant.take_samples("bit_rpm"))
                        if it.trip_reason:
                            sup.trip(it.trip_reason)
                        it.events += [f"LIMIT_{n.upper()}" for n in sup.check_measurements(m, period)]
                    modes.update(safe=sup.safe_state, m=m, sent=sent, drill_released=sup.drill_released,
                                 stick_slip=it.stick_slip, dt=period)
                    proposed = modes.proposal(ctrl.propose(stick_slip=it.stick_slip) if modes.drilling else None, sent)
                    sent = sup.authorize(proposed)
                    if link_up and rtt is not None:
                        try:
                            await plant.write(sent)
                        except LinkError as e:
                            sup.trip(f"link lost: {e}")
                            link_up = False

                    # ---- LOG ----
                    events = it.events + events
                    events += [e.kind for e in sup.events[seen:] if e.kind in SUPERVISOR_EVENTS]
                    seen = len(sup.events)
                    stamp = utc_now_iso()
                    for change, name, level in alarms.update(events, period, stamp):
                        print(f"{stamp} alarm {change} {name} ({level})")
                    log.write(csv_row(m, sent, it, sup, events, alarms, mode=modes.mode,
                                      rtt_ms=_r(rtt, 2), link_age_s=_r(plant.link_age_s, 2),
                                      read_ms=_r(plant.last_read_ms, 2) if m else None), time_utc=stamp)
                    # Fixed schedule (no drift), so the CSV keeps >= 1 Hz. After a stall longer
                    # than a period, resynchronize instead of firing the missed cycles in a burst.
                    next_t += period
                    if loop.time() - next_t > period:
                        next_t = loop.time()
                    await asyncio.sleep(max(0.0, next_t - loop.time()))
            finally:
                if reconnecting is not None and not reconnecting.done():
                    reconnecting.cancel()
                    await asyncio.gather(reconnecting, return_exceptions=True)
                if link_up:
                    try:
                        await plant.write_safe_defaults()        # whatever happens, finish safe
                    except LinkError as e:
                        print("WARNING: could not write the safe state on exit:", e)
                else:
                    print("WARNING: server unreachable on exit; the simulator keeps its last safe values")
    finally:
        await plant.close()
    for e in sup.events:
        print(f"[{e.kind}] {e.detail}")
    sup.alarm_history = alarms.history         # for callers (tests, EOW report)
    return sup


def main():
    ap = argparse.ArgumentParser(description="Drillbotics UBA control loop")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--csv", help="run CSV path (default: `csv` in the config)")
    args = ap.parse_args()
    asyncio.run(run(load_config(args.config), args.seconds, args.csv))


if __name__ == "__main__":
    main()
