"""Controlador de ejemplo (lugar de trabajo del Equipo C).

Solo PROPONE set-points; el supervisor de seguridad decide qué se envía.
Lógica tomada y ordenada del primer prototipo del equipo con OpenLab:
  - si hay oscilación de torque (posible stick-slip): bajar WOB 15 % y subir RPM;
  - si no: subir WOB de a poco hacia el objetivo y volver la RPM a la nominal.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SimpleController:
    wob_target_kN: float = 80.0
    wob_step_kN: float = 0.6       # cuánto sube el WOB por ciclo
    rpm_nominal: float = 120.0
    rpm_max: float = 160.0
    flow_Lmin: float = 2400.0
    wob_kN: float = 10.0
    rpm: float = 110.0

    def propose(self, stick_slip: bool) -> dict[str, float]:
        if stick_slip:
            self.wob_kN = max(5.0, self.wob_kN * 0.85)
            self.rpm = min(self.rpm_max, self.rpm + 10.0)
        else:
            self.wob_kN = min(self.wob_target_kN, self.wob_kN + self.wob_step_kN)
            if self.rpm > self.rpm_nominal:
                self.rpm = max(self.rpm_nominal, self.rpm - 2.0)
            elif self.rpm < self.rpm_nominal:
                self.rpm = min(self.rpm_nominal, self.rpm + 5.0)
        return {"wob_sp": self.wob_kN, "rpm_sp": self.rpm, "flow_sp": self.flow_Lmin, "drill_enable": 1}
