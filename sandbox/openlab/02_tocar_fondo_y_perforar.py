"""Paso 2 con OpenLab: tocar fondo y perforar con supervisor de seguridad.

Basado en el primer prototipo del equipo (notebook de Colab), con tres arreglos:

  1. TOCAR FONDO: la simulación arranca con el trépano 50 m arriba del fondo.
     El prototipo nunca bajaba la sarta, por eso el torque y el ROP daban 0.
     Acá primero se baja con TopOfStringVelocity hasta apoyar.
  2. NOMBRES DE SET-POINTS: el prototipo escribía `setpoints.RPM` y `DesiredWOB`
     sin activar el auto-driller; en su corrida `current_setpoints()` mostraba
     SurfaceRPM = 0 y WOBAutoDriller = False, o sea que esas órdenes no se
     aplicaban. Acá se usan los nombres del tutorial oficial "WOB Auto Driller":
     SurfaceRPM, DesiredWOB + WOBAutoDriller, FlowRateIn, TopOfStringVelocity.
  3. ALARMA DE CAUDAL: al prender las bombas el caudal de salida tarda en igualar
     al de entrada; el prototipo lo tomaba como kick y apagaba la perforación
     para siempre. Acá el monitor espera a que se estabilice la circulación y
     pide varios segundos seguidos fuera de rango, y el supervisor está separado
     del control.

NO PROBADO TODAVÍA contra OpenLab (requiere credenciales). Al correrlo por primera
vez, revisar la salida de `current_setpoints()` para confirmar que los nombres se
aplican. La cuenta de prueba permite UNA simulación a la vez: el `finally` la cierra
siempre.

Correr desde la raíz del repo:  python sandbox/openlab/02_tocar_fondo_y_perforar.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from control.ejemplo import SimpleController  # noqa: E402
from data import units as u  # noqa: E402
from logging_csv.writer import RunLogger  # noqa: E402
from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor  # noqa: E402
from safety.supervisor import Limit, SafetySupervisor  # noqa: E402
from sandbox.openlab._sesion import session  # noqa: E402

CONFIG_PLANTILLA = "8cf23008-abd5-4bdf-95ad-9d760c2669d3"   # UUID de la plantilla web usada por el equipo
NOMBRE_CASO = "Plantilla_UBA"
SEGUNDOS_PERFORANDO = 120
TAGS = ["BitDepth", "SPP", "SurfaceTorque", "InstantaneousROP", "HookLoad", "FlowRateIn", "FlowRateOut"]

# Límites provisorios en unidades "humanas" (los define A/B/C). El prototipo usaba WOB < 40 kN.
SUP = SafetySupervisor(
    limits={"wob_sp": Limit(0, 38, 2), "rpm_sp": Limit(0, 180, 10),
            "flow_sp": Limit(0, 2400, 200), "drill_enable": Limit(0, 1)},
    safe_setpoints={"drill_enable": 0, "wob_sp": 0, "rpm_sp": 0, "flow_sp": 1500},
    watchdog_timeout_s=30,
)


def aplicar(sim, sp: dict) -> None:
    """Traduce set-points del proyecto (kN, rev/min, L/min) a OpenLab (SI)."""
    sim.setpoints.FlowRateIn = u.lpm_to_m3s(sp["flow_sp"])
    sim.setpoints.SurfaceRPM = u.rpm_to_revs(sp["rpm_sp"])
    sim.setpoints.DesiredWOB = u.kn_to_n(sp["wob_sp"])
    sim.setpoints.WOBAutoDriller = bool(sp["drill_enable"])
    if not sp["drill_enable"]:
        sim.setpoints.TopOfStringVelocity = 0.0      # estado seguro: no avanzar


def leer(sim, t: int) -> dict:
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
        config_id = s.configuration_id(NOMBRE_CASO)
    except Exception:
        s.create_configuration(NOMBRE_CASO, s.configuration_data(CONFIG_PLANTILLA))
        config_id = s.configuration_id(NOMBRE_CASO)
    fondo = float(s.max_configuration_depth(config_id))
    sim = s.create_simulation(NOMBRE_CASO, sim_name="Sandbox_UBA_tocar_fondo", initial_bit_depth=fondo - 50.0)

    flow_mon = FlowBalanceMonitor(threshold_lpm=180, warmup_s=60, persist_s=5)
    torque_mon = TorqueOscillationMonitor(window_s=5, threshold_knm=1.5)
    ctrl = SimpleController(wob_target_kN=25, wob_kN=5, flow_Lmin=1800)
    t = 0
    try:
        # --- Fase 1: circular y bajar hasta tocar fondo ---
        sim.setpoints.FlowRateIn = u.lpm_to_m3s(1800)
        sim.setpoints.SurfaceRPM = u.rpm_to_revs(60)
        sim.setpoints.DesiredWOB = u.kn_to_n(5)
        sim.setpoints.WOBAutoDriller = True
        sim.setpoints.TopOfStringVelocity = 0.5          # m/s, como en el tutorial oficial
        print("Set-points activos:", sim.current_setpoints())   # verificar que los nombres se aplicaron
        for _ in range(300):
            t += 1
            sim.step(t)
            m = leer(sim, t)
            flow_mon.update(m["flow_in"], m["flow_out"])  # también cuenta la estabilización
            if m["bit_depth"] >= fondo - 0.2:
                print(f"t={t}s: trépano en el fondo ({m['bit_depth']:.2f} m)")
                break
        else:
            print("No tocó fondo en 300 s: revisar set-points.")
            return

        # --- Fase 2: perforar con control + supervisor ---
        SUP.reset("sandbox: fondo alcanzado")
        with RunLogger("corridas/openlab_sandbox.csv") as log:
            for _ in range(SEGUNDOS_PERFORANDO):
                t += 1
                SUP.heartbeat()
                # m = última lectura (del paso anterior)
                alarma = flow_mon.update(m["flow_in"], m["flow_out"])
                stick = torque_mon.update(m["torque"])
                if alarma:
                    SUP.trip(f"alarma de caudal: {alarma}")
                sp = SUP.authorize(ctrl.propose(stick_slip=stick))
                aplicar(sim, sp)
                sim.step(t)
                m = leer(sim, t)
                log.write({"bit_depth_m": m["bit_depth"], "torque_kNm": m["torque"], "spp_MPa": m["spp"],
                           "flow_in_Lmin": m["flow_in"], "flow_out_Lmin": m["flow_out"], "rop_mh": m["rop"],
                           "hookload_kN": m["hookload"], "wob_sp_kN": sp["wob_sp"], "rpm_sp": sp["rpm_sp"],
                           "flow_sp_Lmin": sp["flow_sp"], "estado": "SEGURO" if SUP.safe_state else "AUTO",
                           "evento": alarma or ("STICK_SLIP" if stick else "")})
                if t % 10 == 0:
                    print(f"t={t:4d}s | prof {m['bit_depth']:8.2f} m | WOB sp {sp['wob_sp']:5.1f} kN | "
                          f"RPM sp {sp['rpm_sp']:5.1f} | torque {m['torque']:5.2f} kN·m | ROP {m['rop']:5.1f} m/h")
                if SUP.safe_state:
                    print("Estado seguro:", SUP.safe_reason)
                    break
    finally:
        sim.stop()                                        # libera el cupo (1 simulación a la vez)
        print("Simulación detenida. Eventos del supervisor:")
        for e in SUP.events:
            print(f"  [{e.kind}] {e.detail}")


if __name__ == "__main__":
    main()
