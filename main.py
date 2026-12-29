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
from pathlib import Path

import yaml

from control.example import SimpleController
from interface.client import PlantInterface
from logging_csv.writer import RunLogger
from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor
from safety.supervisor import SafetySupervisor


def load_config(path: str = "config/config.yaml") -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    local = Path(path).with_name("config.local.yaml")
    if local.exists():                      # local values override the repo's
        cfg.update(yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    return cfg


async def run(cfg: dict, seconds: float, csv_path: str | None = None) -> SafetySupervisor:
    period = float(cfg.get("loop_period_s", 1.0))
    al = cfg["alarms"]
    sup = SafetySupervisor.from_config(cfg)
    flow_mon = FlowBalanceMonitor(al["flow_threshold_Lmin"], al["flow_warmup_s"], al["flow_persistence_s"])
    torque_mon = TorqueOscillationMonitor(int(al["torque_window_s"]), al["torque_threshold_kNm"])
    ctrl = SimpleController()

    async with PlantInterface(cfg) as plant:
        for note in plant.notes:
            print("note:", note)
        print("signals found:", ", ".join(sorted(plant.nodes)))
        await plant.write_safe_defaults()
        sup.reset("startup verified")             # in competition: confirmed by the operator
        with RunLogger(csv_path or cfg["csv"]) as log:
            try:
                steps = int(seconds / period)
                for _ in range(steps):
                    t0 = asyncio.get_running_loop().time()
                    sup.heartbeat()
                    m = await plant.read_all()                                   # OBSERVE
                    event = ""
                    flow_alarm = flow_mon.update(m["flow_in"], m["flow_out"], period)   # INTERPRET
                    stick = torque_mon.update(m["torque"])
                    if flow_alarm:
                        sup.trip(f"flow alarm: {flow_alarm}")
                        event = flow_alarm
                    elif stick:
                        event = "STICK_SLIP"
                    proposed = ctrl.propose(stick_slip=stick)                    # DECIDE
                    sent = sup.authorize(proposed)                              # AUTHORIZE
                    await plant.write(sent)                                     # ACT
                    log.write({                                                 # LOG
                        "bit_depth_m": m.get("bit_depth"), "hole_depth_m": m.get("hole_depth"),
                        "torque_kNm": m.get("torque"), "spp_MPa": m.get("spp"),
                        "flow_in_Lmin": m.get("flow_in"), "flow_out_Lmin": m.get("flow_out"),
                        "rop_mh": m.get("rop"), "hookload_kN": m.get("hookload"),
                        "wob_sp_kN": sent.get("wob_sp"), "rpm_sp": sent.get("rpm_sp"),
                        "flow_sp_Lmin": sent.get("flow_sp"),
                        "state": "SAFE" if sup.safe_state else "AUTO", "event": event,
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
