"""Step 2 with OpenLab: tag bottom and drill with the safety supervisor.

Based on the team's first prototype (Colab notebook), with three fixes:

  1. TAG BOTTOM: the simulation starts with the bit 50 m above bottom.
     The prototype never lowered the string, which is why torque and ROP were 0.
     Here the string is first lowered with TopOfStringVelocity until it touches bottom.
  2. SET-POINT NAMES: the prototype wrote `setpoints.RPM` and `DesiredWOB`
     without enabling the auto-driller; in its run `current_setpoints()` showed
     SurfaceRPM = 0 and WOBAutoDriller = False, meaning those commands were not
     applied. Here the names from the official "WOB Auto Driller" tutorial are used:
     SurfaceRPM, DesiredWOB + WOBAutoDriller, FlowRateIn, TopOfStringVelocity.
  3. FLOW ALARM: when the pumps start, flow out takes a while to match flow in;
     the prototype took this as a kick and shut drilling down for good. Here the
     monitor waits for circulation to stabilize and requires several consecutive
     seconds out of range, and the supervisor is separate from control.

NOT TESTED YET against OpenLab (requires credentials). When running it for the
first time, check the output of `current_setpoints()` to confirm the names are
applied. The trial account allows ONE simulation at a time: the `finally` always
closes it.

Run from the repo root:  python sandbox/openlab/02_tag_bottom_and_drill.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from control.example import SimpleController  # noqa: E402
from data import units as u  # noqa: E402
from logging_csv.writer import RunLogger  # noqa: E402
from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor  # noqa: E402
from safety.supervisor import Limit, SafetySupervisor  # noqa: E402
from sandbox.openlab._session import session  # noqa: E402

TEMPLATE_CONFIG = "8cf23008-abd5-4bdf-95ad-9d760c2669d3"   # UUID of the web template used by the team
CASE_NAME = "Plantilla_UBA"     # name of the configuration already saved in the team's OpenLab account
DRILLING_SECONDS = 120
TAGS = ["BitDepth", "SPP", "SurfaceTorque", "InstantaneousROP", "HookLoad", "FlowRateIn", "FlowRateOut"]

# Provisional limits in "human" units (defined by A/B/C). The prototype used WOB < 40 kN.
SUP = SafetySupervisor(
    limits={"wob_sp": Limit(0, 38, 2), "rpm_sp": Limit(0, 180, 10),
            "flow_sp": Limit(0, 2400, 200), "drill_enable": Limit(0, 1)},
    safe_setpoints={"drill_enable": 0, "wob_sp": 0, "rpm_sp": 0, "flow_sp": 1500},
    watchdog_timeout_s=30,
)


def apply(sim, sp: dict) -> None:
    """Translate project set-points (kN, rev/min, L/min) to OpenLab (SI)."""
    sim.setpoints.FlowRateIn = u.lpm_to_m3s(sp["flow_sp"])
    sim.setpoints.SurfaceRPM = u.rpm_to_revs(sp["rpm_sp"])
    sim.setpoints.DesiredWOB = u.kn_to_n(sp["wob_sp"])
    sim.setpoints.WOBAutoDriller = bool(sp["drill_enable"])
    if not sp["drill_enable"]:
        sim.setpoints.TopOfStringVelocity = 0.0      # safe state: do not advance


def read(sim, t: int) -> dict:
    sim.get_results(t, TAGS)
    r = sim.results
    return {
        "bit_depth": r.BitDepth[t], "spp": u.pa_to_mpa(r.SPP[t]),
        "torque": u.nm_to_knm(r.SurfaceTorque[t]), "rop": u.ms_to_mh(r.InstantaneousROP[t]),
        "hookload": u.n_to_kn(r.HookLoad[t]),
        "flow_in": u.m3s_to_lpm(r.FlowRateIn[t]), "flow_out": u.m3s_to_lpm(r.FlowRateOut[t]),
    }


def main():
    s = session()
    try:
        config_id = s.configuration_id(CASE_NAME)
    except Exception:
        s.create_configuration(CASE_NAME, s.configuration_data(TEMPLATE_CONFIG))
        config_id = s.configuration_id(CASE_NAME)
    bottom = float(s.max_configuration_depth(config_id))
    sim = s.create_simulation(CASE_NAME, sim_name="Sandbox_UBA_tag_bottom", initial_bit_depth=bottom - 50.0)

    flow_mon = FlowBalanceMonitor(threshold_lpm=180, warmup_s=60, persist_s=5)
    torque_mon = TorqueOscillationMonitor(window_s=5, threshold_knm=1.5)
    ctrl = SimpleController(wob_target_kN=25, wob_kN=5, flow_Lmin=1800)
    t = 0
    try:
        # --- Phase 1: circulate and lower until tagging bottom ---
        sim.setpoints.FlowRateIn = u.lpm_to_m3s(1800)
        sim.setpoints.SurfaceRPM = u.rpm_to_revs(60)
        sim.setpoints.DesiredWOB = u.kn_to_n(5)
        sim.setpoints.WOBAutoDriller = True
        sim.setpoints.TopOfStringVelocity = 0.5          # m/s, as in the official tutorial
        print("Active set-points:", sim.current_setpoints())   # check that the names were applied
        for _ in range(300):
            t += 1
            sim.step(t)
            m = read(sim, t)
            flow_mon.update(m["flow_in"], m["flow_out"])  # also counts towards warm-up
            if m["bit_depth"] >= bottom - 0.2:
                print(f"t={t}s: bit on bottom ({m['bit_depth']:.2f} m)")
                break
        else:
            print("Did not tag bottom within 300 s: check set-points.")
            return

        # --- Phase 2: drill with control + supervisor ---
        SUP.reset("sandbox: bottom reached")
        with RunLogger("runs/openlab_sandbox.csv") as log:
            for _ in range(DRILLING_SECONDS):
                t += 1
                SUP.heartbeat()
                # m = last reading (from the previous step)
                alarm = flow_mon.update(m["flow_in"], m["flow_out"])
                stick = torque_mon.update(m["torque"])
                if alarm:
                    SUP.trip(f"flow alarm: {alarm}")
                sp = SUP.authorize(ctrl.propose(stick_slip=stick))
                apply(sim, sp)
                sim.step(t)
                m = read(sim, t)
                log.write({"bit_depth_m": m["bit_depth"], "torque_kNm": m["torque"], "spp_MPa": m["spp"],
                           "flow_in_Lmin": m["flow_in"], "flow_out_Lmin": m["flow_out"], "rop_mh": m["rop"],
                           "hookload_kN": m["hookload"], "wob_sp_kN": sp["wob_sp"], "rpm_sp": sp["rpm_sp"],
                           "flow_sp_Lmin": sp["flow_sp"], "state": "SAFE" if SUP.safe_state else "AUTO",
                           "event": alarm or ("STICK_SLIP" if stick else "")})
                if t % 10 == 0:
                    print(f"t={t:4d}s | depth {m['bit_depth']:8.2f} m | WOB sp {sp['wob_sp']:5.1f} kN | "
                          f"RPM sp {sp['rpm_sp']:5.1f} | torque {m['torque']:5.2f} kN·m | ROP {m['rop']:5.1f} m/h")
                if SUP.safe_state:
                    print("Safe state:", SUP.safe_reason)
                    break
    finally:
        sim.stop()                                        # frees the slot (1 simulation at a time)
        print("Simulation stopped. Supervisor events:")
        for e in SUP.events:
            print(f"  [{e.kind}] {e.detail}")


if __name__ == "__main__":
    main()
