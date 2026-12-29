"""Main loop: Observe -> Interpret -> Decide -> Authorize -> Act -> Log.

Run against the practice server (in another terminal: python -m tests.practice_server):
    python main.py --seconds 60

Startup sequence (see docs/architecture.md):
  1. connect and discover signals via D-WIS (if a required one is missing, it does not start)
  2. write safe values (drilling off)
  3. release the safe state (in competition: operator confirmation)
  4. control loop at `loop_period_s`, with supervisor, alarms and CSV
On exit (end, Ctrl+C or error) the safe state is always written again.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from control.example import SimpleController
from interface.client import PlantInterface
from logging_csv.writer import RunLogger
from models.mechanics import bit_area_m2, mse_mpa
from models.well import DEFAULT_PATH, WellModel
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
        self.well = well
        self.bit_area = bit_area_m2(well.hole_d)
        self.flow = FlowBalanceMonitor(al["flow_threshold_Lmin"], al["flow_warmup_s"], al["flow_persistence_s"])
        self.ssi = StickSlipMonitor(int(al["ssi_window"]), al["ssi_warning"], al["ssi_critical"])
        self.torque = TorqueOscillationMonitor(int(al["torque_window_s"]), al["torque_threshold_kNm"])
        self.geo = GeopressureMonitor(well, al["geopressure_persist_s"])

    def step(self, m: dict, last_sent: dict, dt: float) -> Interpretation:
        it = Interpretation()
        flow_alarm = self.flow.update(m["flow_in"], m["flow_out"], dt)
        if flow_alarm:
            it.events.append(flow_alarm)
            it.trip_reason = f"flow alarm: {flow_alarm}"

        if "bit_rpm" in m:                                    # SSI needs downhole RPM
            ssi_event = self.ssi.update(m["bit_rpm"], last_sent.get("rpm_sp", 0.0))
            it.stick_slip = ssi_event == "STICK_SLIP"
            if ssi_event:
                it.events.append(ssi_event)
        elif self.torque.update(m["torque"]):                 # fallback: surface torque oscillation
            it.stick_slip = True
            it.events.append("STICK_SLIP")

        depth, ecd = m["bit_depth"], m.get("ecd")
        if ecd is not None:
            geo_event = self.geo.update(depth, ecd, dt)
            if geo_event:
                it.events.append(geo_event)
                it.trip_reason = it.trip_reason or f"geopressure: {geo_event}"

        layer = self.well.layer_at(depth)
        wob, rpm, rop = last_sent.get("wob_sp", 0), last_sent.get("rpm_sp", 0), m.get("rop") or 0
        it.derived = {
            "layer": layer.id if layer else "",
            "ccs_MPa": self.well.ccs_mpa(depth, ecd),
            # Surface MSE: set-point WOB/RPM and surface torque (no downhole WOB/TOB signal yet).
            "mse_MPa": mse_mpa(wob, rpm, m["torque"], self.bit_area, rop) if rop > 0.1 and wob > 0 else None,
            "ssi": self.ssi.ssi if "bit_rpm" in m else None,
        }
        return it


async def run(cfg: dict, seconds: float, csv_path: str | None = None) -> SafetySupervisor:
    period = float(cfg.get("loop_period_s", 1.0))
    well = WellModel.from_yaml(cfg.get("well_model", DEFAULT_PATH))
    sup = SafetySupervisor.from_config(cfg)
    interp = Interpreter(cfg, well)
    ctrl = SimpleController()

    async with PlantInterface(cfg) as plant:
        for note in plant.notes:
            print("note:", note)
        print("signals found:", ", ".join(sorted(plant.nodes)))
        await plant.write_safe_defaults()
        sup.reset("startup verified")             # in competition: confirmed by the operator
        with RunLogger(csv_path or cfg["csv"]) as log:
            try:
                sent: dict[str, float] = {}
                steps = int(seconds / period)
                for _ in range(steps):
                    t0 = asyncio.get_running_loop().time()
                    sup.heartbeat()
                    m = await plant.read_all()                                   # OBSERVE
                    it = interp.step(m, sent, period)                            # INTERPRET
                    if it.trip_reason:
                        sup.trip(it.trip_reason)
                    it.events += [f"LIMIT_{name.upper()}" for name in sup.check_measurements(m, period)]
                    proposed = ctrl.propose(stick_slip=it.stick_slip)            # DECIDE
                    sent = sup.authorize(proposed)                               # AUTHORIZE
                    await plant.write(sent)                                      # ACT
                    log.write({                                                  # LOG
                        "bit_depth_m": m.get("bit_depth"), "hole_depth_m": m.get("hole_depth"),
                        "torque_kNm": m.get("torque"), "spp_MPa": m.get("spp"),
                        "flow_in_Lmin": m.get("flow_in"), "flow_out_Lmin": m.get("flow_out"),
                        "rop_mh": m.get("rop"), "hookload_kN": m.get("hookload"),
                        "bit_rpm": m.get("bit_rpm"), "ecd_kgm3": m.get("ecd"),
                        "wob_sp_kN": sent.get("wob_sp"), "rpm_sp": sent.get("rpm_sp"),
                        "flow_sp_Lmin": sent.get("flow_sp"), **it.derived,
                        "state": "SAFE" if sup.safe_state else "AUTO", "event": "|".join(it.events),
                    })
                    elapsed = asyncio.get_running_loop().time() - t0
                    await asyncio.sleep(max(0.0, period - elapsed))
            finally:
                await plant.write_safe_defaults()        # whatever happens, finish safe
    for e in sup.events:
        print(f"[{e.kind}] {e.detail}")
    return sup


def main():
    ap = argparse.ArgumentParser(description="Drillbotics UBA control loop")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--seconds", type=float, default=60)
    args = ap.parse_args()
    asyncio.run(run(load_config(args.config), args.seconds))


if __name__ == "__main__":
    main()
