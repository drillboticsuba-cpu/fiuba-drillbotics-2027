"""Drillstring, top-drive and bit mechanics.

Implements the Phase I report §6.4 (bit model: Pessier & Fear / Teale) and §6.5
(buckling, twist-off, DLS fatigue, top-drive envelope) with the parameters of
config/well_gsj.yaml. These calculations are what the safety limits in
config/config.yaml come from (tests/test_config_consistency.py checks it).

Units: kN, kN·m, MPa, m, m/h, rev/min.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from models.well import WellModel


# ---------- off-bottom (rotary) torque ----------
def off_bottom_torque_kn_m(well: WellModel, md_m: float, step_m: float = 10.0) -> float:
    """Soft-string rotating torque of the string (no curvature term): T = μ · r_tj · Σ w_b · sin(inc) · Δs.

    Tool-joint radius taken as the pipe OD radius. Small while the hole is near
    vertical; grows along the build and tangent sections.
    """
    mu = well.p["design"]["friction_factor_open_hole"]
    r = well.p["drillstring"]["drill_pipe"]["od_m"] / 2
    w = buoyed_weight_n_m(well)
    n, total, s = max(1, int(md_m / step_m)), 0.0, 0.0
    ds = md_m / n
    for _ in range(n):
        s += ds
        total += w * math.sin(math.radians(well.inclination_deg_at_md(s - ds / 2))) * ds
    return mu * r * total / 1000.0


# ---------- tubulars ----------
@dataclass(frozen=True)
class Tubular:
    od_m: float
    id_m: float

    @property
    def area_m2(self) -> float:
        return math.pi / 4 * (self.od_m ** 2 - self.id_m ** 2)

    @property
    def inertia_m4(self) -> float:
        return math.pi / 64 * (self.od_m ** 4 - self.id_m ** 4)

    @property
    def polar_m4(self) -> float:
        return 2 * self.inertia_m4


def drill_pipe(well: WellModel) -> Tubular:
    dp = well.p["drillstring"]["drill_pipe"]
    return Tubular(dp["od_m"], dp["id_m"])


def drill_pipe_premium(well: WellModel) -> Tubular:
    """API Class 2 Premium pipe: reduced wall, same ID (report B.2)."""
    dp = well.p["drillstring"]["drill_pipe"]
    wall = (dp["od_m"] - dp["id_m"]) / 2 * dp["class2_wall_fraction"]
    return Tubular(dp["id_m"] + 2 * wall, dp["id_m"])


def buoyed_weight_n_m(well: WellModel) -> float:
    return well.p["drillstring"]["drill_pipe"]["weight_kg_m"] * well.g * well.buoyancy_factor()


# ---------- buckling -> WOB limit (report §6.5-1, B.3.2) ----------
def sinusoidal_buckling_kn(well: WellModel, inclination_deg: float | None = None) -> float:
    """Paslay–Dawson: F_sin = 2 · √(E·I·w_b·sin θ / r)."""
    inc = well.p["trajectory"]["hold_inclination_deg"] if inclination_deg is None else inclination_deg
    pipe = drill_pipe(well)
    e = well.p["drillstring"]["youngs_modulus_gpa"] * 1e9
    r = (well.hole_d - pipe.od_m) / 2
    f = 2 * math.sqrt(e * pipe.inertia_m4 * buoyed_weight_n_m(well) * math.sin(math.radians(inc)) / r)
    return f / 1000.0


def helical_buckling_kn(well: WellModel) -> float:
    return math.sqrt(2) * sinusoidal_buckling_kn(well)


def wob_limit_kn(well: WellModel) -> float:
    return sinusoidal_buckling_kn(well) / well.p["design"]["safety_factor"]["buckling"]


# ---------- twist-off (report §6.5-2, B.3.3) ----------
def von_mises_torque_kn_m(well: WellModel) -> float:
    """Pipe-body yield torque under the worst pick-up tension (Class 2 Premium pipe)."""
    dp = well.p["drillstring"]["drill_pipe"]
    pipe = drill_pipe_premium(well)
    sigma_a = well.p["design"]["pickup_hookload_td_kn"] * 1e3 / pipe.area_m2 / 1e6      # MPa
    tau = math.sqrt(dp["yield_mpa"] ** 2 - sigma_a ** 2) / math.sqrt(3)                  # MPa
    return tau * 1e6 * pipe.polar_m4 / (pipe.od_m / 2) / 1000.0


def twist_off_limit_kn_m(well: WellModel) -> float:
    return von_mises_torque_kn_m(well) / well.p["design"]["safety_factor"]["twist_off"]


# ---------- DLS fatigue (report §6.5-4, B.3.6) ----------
def dls_fatigue_calc_deg_30m(well: WellModel) -> float:
    """Lubinski / API RP 7G cyclic bending fatigue at the KOP."""
    dp = well.p["drillstring"]["drill_pipe"]
    d = well.p["design"]
    pipe = drill_pipe(well)
    ei = well.p["drillstring"]["youngs_modulus_gpa"] * 1e9 * pipe.inertia_m4
    tension = d["tension_at_kop_kn"] * 1e3
    kl = math.sqrt(tension / ei) * dp["half_joint_length_m"]
    magnification = kl / math.tanh(kl)
    sigma_t = tension / pipe.area_m2 / 1e6
    sigma_allow = d["fatigue_endurance_mpa"] * (1 - sigma_t / dp["ultimate_mpa"])          # Goodman
    curvature = sigma_allow * 1e6 / (ei / pipe.inertia_m4 * pipe.od_m / 2 * magnification)  # rad/m
    return math.degrees(curvature) * 30.0


def dls_limit_deg_30m(well: WellModel) -> float:
    return dls_fatigue_calc_deg_30m(well) / well.p["design"]["safety_factor"]["dls_fatigue"]


# ---------- top drive (report §6.2, Fig. 6.2b) ----------
@dataclass(frozen=True)
class TopDriveEnvelope:
    max_torque_kn_m: float
    knee_rpm: float
    max_rpm: float

    @classmethod
    def from_well(cls, well: WellModel) -> TopDriveEnvelope:
        return cls(**well.p["rig"]["top_drive"])

    @property
    def power_kw(self) -> float:
        return self.max_torque_kn_m * self.knee_rpm * 2 * math.pi / 60.0

    def max_torque_at(self, rpm: float) -> float:
        """Constant torque up to the knee, then constant power (T = P / ω)."""
        if rpm <= self.knee_rpm:
            return self.max_torque_kn_m
        return self.power_kw / (rpm * 2 * math.pi / 60.0)


# ---------- bit model (report §6.4) ----------
def bit_area_m2(diameter_m: float) -> float:
    return math.pi * diameter_m ** 2 / 4


def torque_on_bit_kn_m(af: float, ab: float, diameter_m: float, wob_kn: float) -> float:
    """Pessier & Fear, SI: TOB = (1/3) · μ · D_b · WOB, with μ = af · ab."""
    return af * ab * diameter_m * wob_kn / 3.0


def mse_mpa(wob_kn: float, rpm: float, torque_kn_m: float, area_m2: float, rop_m_h: float) -> float:
    """Teale MSE, SI: [WOB/A_b + 120π·RPM·T / (A_b·ROP)] × 10⁻³."""
    return (wob_kn / area_m2 + 120 * math.pi * rpm * torque_kn_m / (area_m2 * rop_m_h)) * 1e-3


def rop_axial_m_h(rpm: float, tob_kn_m: float, area_m2: float, ccs_mpa: float, eta: float, wob_kn: float) -> float:
    """ROP for MSE = CCS / η (non-founder conditions)."""
    return 120 * math.pi * rpm * tob_kn_m / (area_m2 * (1000 * ccs_mpa / eta) - wob_kn)


def rop_lateral_m_h(rop_axial: float, side_cutting_factor: float, side_force_kn: float, wob_kn: float) -> float:
    return rop_axial * side_cutting_factor * side_force_kn / wob_kn


@dataclass(frozen=True)
class BitResponse:
    mu: float
    tob_kn_m: float
    rop_axial_m_h: float
    rop_lateral_m_h: float
    target_mse_mpa: float


def bit_response(well: WellModel, tvd: float, wob_kn: float, rpm: float, side_force_kn: float = 0.0) -> BitResponse:
    """Bit model at a depth (report Table 6.4), with the layer's CCS and af."""
    layer = well.layer_at(tvd)
    b = well.p["bit"]
    area = bit_area_m2(well.hole_d)
    ccs = well.ccs_mpa(tvd)
    mu = layer.af * b["aggressiveness_ab"]
    tob = torque_on_bit_kn_m(layer.af, b["aggressiveness_ab"], well.hole_d, wob_kn)
    rop = rop_axial_m_h(rpm, tob, area, ccs, b["drilling_efficiency_eta"], wob_kn)
    lateral = rop_lateral_m_h(rop, b["side_cutting_factor"], side_force_kn, wob_kn)
    return BitResponse(mu, tob, rop, lateral, ccs / b["drilling_efficiency_eta"])
