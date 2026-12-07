"""Lazo principal: Observar -> Interpretar -> Decidir -> Autorizar -> Actuar -> Registrar.

Correr contra el servidor de práctica (en otra terminal: python -m tests.servidor_practica):
    python main.py --segundos 60

Secuencia de arranque (ver docs/arquitectura.md):
  1. conectar y descubrir señales por D-WIS (si falta una obligatoria, no arranca)
  2. escribir valores seguros (perforación apagada)
  3. liberar el estado seguro (en competencia: confirmación del operador)
  4. lazo de control a `periodo_lazo_s`, con supervisor, alarmas y CSV
Al salir (fin, Ctrl+C o error) siempre se vuelve a escribir el estado seguro.
"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import yaml

from control.ejemplo import SimpleController
from interface.client import PlantInterface
from logging_csv.writer import RunLogger
from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor
from safety.supervisor import SafetySupervisor


def load_config(path: str = "config/config.yaml") -> dict:
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    local = Path(path).with_name("config.local.yaml")
    if local.exists():                      # valores locales pisan a los del repo
        cfg.update(yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    return cfg


async def run(cfg: dict, seconds: float, csv_path: str | None = None) -> SafetySupervisor:
    period = float(cfg.get("periodo_lazo_s", 1.0))
    al = cfg["alarmas"]
    sup = SafetySupervisor.from_config(cfg)
    flow_mon = FlowBalanceMonitor(al["caudal_umbral_Lmin"], al["caudal_estabilizacion_s"], al["caudal_persistencia_s"])
    torque_mon = TorqueOscillationMonitor(int(al["torque_ventana_s"]), al["torque_umbral_kNm"])
    ctrl = SimpleController()

    async with PlantInterface(cfg) as plant:
        for note in plant.notes:
            print("aviso:", note)
        print("señales encontradas:", ", ".join(sorted(plant.nodes)))
        await plant.write_safe_defaults()
        sup.reset("arranque verificado")          # en competencia: lo confirma el operador
        with RunLogger(csv_path or cfg["csv"]) as log:
            try:
                steps = int(seconds / period)
                for _ in range(steps):
                    t0 = asyncio.get_running_loop().time()
                    sup.heartbeat()
                    m = await plant.read_all()                                   # OBSERVAR
                    evento = ""
                    flow_alarm = flow_mon.update(m["flow_in"], m["flow_out"], period)   # INTERPRETAR
                    stick = torque_mon.update(m["torque"])
                    if flow_alarm:
                        sup.trip(f"alarma de caudal: {flow_alarm}")
                        evento = flow_alarm
                    elif stick:
                        evento = "STICK_SLIP"
                    proposed = ctrl.propose(stick_slip=stick)                    # DECIDIR
                    sent = sup.authorize(proposed)                              # AUTORIZAR
                    await plant.write(sent)                                     # ACTUAR
                    log.write({                                                 # REGISTRAR
                        "bit_depth_m": m.get("bit_depth"), "hole_depth_m": m.get("hole_depth"),
                        "torque_kNm": m.get("torque"), "spp_MPa": m.get("spp"),
                        "flow_in_Lmin": m.get("flow_in"), "flow_out_Lmin": m.get("flow_out"),
                        "rop_mh": m.get("rop"), "hookload_kN": m.get("hookload"),
                        "wob_sp_kN": sent.get("wob_sp"), "rpm_sp": sent.get("rpm_sp"),
                        "flow_sp_Lmin": sent.get("flow_sp"),
                        "estado": "SEGURO" if sup.safe_state else "AUTO", "evento": evento,
                    })
                    elapsed = asyncio.get_running_loop().time() - t0
                    await asyncio.sleep(max(0.0, period - elapsed))
            finally:
                await plant.write_safe_defaults()        # pase lo que pase, terminar seguro
    for e in sup.events:
        print(f"[{e.kind}] {e.detail}")
    return sup


def main():
    ap = argparse.ArgumentParser(description="Lazo de control Drillbotics UBA")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--segundos", type=float, default=60)
    args = ap.parse_args()
    asyncio.run(run(load_config(args.config), args.segundos))


if __name__ == "__main__":
    main()
