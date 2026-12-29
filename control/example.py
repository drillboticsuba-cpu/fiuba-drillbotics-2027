"""Example controller (Team C's workspace).

It only PROPOSES set-points; the safety supervisor decides what gets sent.
Logic taken and cleaned up from the team's first prototype with OpenLab:
  - if there is torque oscillation (possible stick-slip): lower WOB 15 % and raise RPM;
  - otherwise: raise WOB gradually towards the target and bring RPM back to nominal.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SimpleController:
    wob_target_kN: float = 80.0
    wob_step_kN: float = 0.6       # how much WOB rises per cycle
    rpm_nominal: float = 120.0
    rpm_max: float = 160.0
    flow_Lmin: float = 1800.0      # nominal operating point of the report (§6.5)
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
