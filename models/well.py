"""Well, formation and hydraulics model of the synthetic test well.

Implements the calculations of the Phase I report, Chapter 6 (§6.1 and §6.5-4) and
Appendix B.3.1/B.3.5, with the parameters of config/well_gsj.yaml. When DSATS
publishes the official 2027 formation model, only the YAML changes.

Depths are TVD RKB in metres unless the name says otherwise (md_*).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import yaml

DEFAULT_PATH = "config/well_gsj.yaml"


@dataclass(frozen=True)
class Layer:
    id: int
    name: str
    lithology: str
    top_m: float
    bot_m: float
    ucs_mpa: float
    phi_deg: float
    pp_kpa_m: float           # pore pressure gradient
    fg_kpa_m: float           # fracture gradient
    target_ecd_kg_m3: float
    af: float                 # formation aggressiveness

    @property
    def mid_m(self) -> float:
        return 0.5 * (self.top_m + self.bot_m)


def mohr_coulomb_ccs(ucs_mpa: float, pc_mpa: float, phi_deg: float) -> float:
    """CCS = UCS + pc · (1 + sin φ) / (1 − sin φ)   (report §3.2, §6.1)."""
    s = math.sin(math.radians(phi_deg))
    return ucs_mpa + pc_mpa * (1 + s) / (1 - s)


class WellModel:
    def __init__(self, params: dict):
        self.p = params
        w = params["well"]
        self.g = w["gravity_m_s2"]
        self.shoe_tvd = w["shoe_depth_tvd_m"]
        self.td_tvd = w["target_depth_tvd_m"]
        self.hole_d = w["hole_diameter_m"]
        self.mud_density = params["fluid"]["mud_density_static_kg_m3"]
        self.layers = [Layer(**layer) for layer in params["layers"]]

    @classmethod
    def from_yaml(cls, path: str | Path = DEFAULT_PATH) -> WellModel:
        return cls(yaml.safe_load(Path(path).read_text(encoding="utf-8")))

    # ---------- formation ----------
    def layer_at(self, tvd: float) -> Layer | None:
        """Layer at a depth; None above the shoe (cased hole) or below TD."""
        for layer in self.layers:
            if layer.top_m <= tvd < layer.bot_m:
                return layer
        last = self.layers[-1]
        return last if tvd == last.bot_m else None

    def temperature_c(self, tvd: float) -> float:
        w = self.p["well"]
        return w["surface_temp_c"] + w["geothermal_grad_c_per_100m"] / 100.0 * tvd

    def grad_to_density(self, kpa_m: float) -> float:
        """Pressure gradient [kPa/m] -> equivalent density [kg/m³]."""
        return kpa_m * 1000.0 / self.g

    def density_to_grad(self, kg_m3: float) -> float:
        """Equivalent density [kg/m³] -> pressure gradient [kPa/m]."""
        return kg_m3 * self.g / 1000.0

    def pore_eq_density(self, tvd: float) -> float | None:
        layer = self.layer_at(tvd)
        return self.grad_to_density(layer.pp_kpa_m) if layer else None

    def fracture_eq_density(self, tvd: float) -> float | None:
        layer = self.layer_at(tvd)
        return self.grad_to_density(layer.fg_kpa_m) if layer else None

    def fracture_limit_eq_density(self, tvd: float) -> float | None:
        """Upper ECD bound at the bit: the lower of the local fracture gradient and the
        shoe limit (the weakest exposed point of the open hole)."""
        fg = self.fracture_eq_density(tvd)
        if fg is None:
            return None
        return min(fg, self.p["fluid"]["shoe_frac_limit_eq_dens_kg_m3"])

    def ccs_mpa(self, tvd: float, ecd_kg_m3: float | None = None) -> float | None:
        """Confined compressive strength at the bit, with pc = BHP − Pp.
        Uses the layer's target ECD when no measured ECD is given."""
        layer = self.layer_at(tvd)
        if layer is None:
            return None
        ecd = layer.target_ecd_kg_m3 if ecd_kg_m3 is None else ecd_kg_m3
        pc = max(0.0, (self.density_to_grad(ecd) - layer.pp_kpa_m) * tvd / 1000.0)
        return mohr_coulomb_ccs(layer.ucs_mpa, pc, layer.phi_deg)

    # ---------- fluid / well control ----------
    def buoyancy_factor(self) -> float:
        return 1.0 - self.mud_density / self.p["drillstring"]["steel_density_kg_m3"]

    def maasp_static_mpa(self) -> float:
        """MAASP = P_frac,shoe − P_hyd,shoe   (report §3.4, B.3.5)."""
        shoe = self.layer_at(self.shoe_tvd)
        p_frac = shoe.fg_kpa_m * self.shoe_tvd / 1000.0
        p_hyd = self.mud_density * self.g * self.shoe_tvd / 1e6
        return p_frac - p_hyd

    def maasp_limit_mpa(self) -> float:
        return self.maasp_static_mpa() / self.p["design"]["safety_factor"]["maasp"]

    # ---------- hydraulics (Bingham Plastic, report §6.5-4 and B.3.5) ----------
    def annulus_area_m2(self, pipe_od_m: float | None = None) -> float:
        od = pipe_od_m or self.p["drillstring"]["drill_pipe"]["od_m"]
        return math.pi / 4 * (self.hole_d ** 2 - od ** 2)

    def min_flow_rate_calc_l_min(self) -> float:
        """Flow for the critical annular velocity of cuttings transport."""
        return self.p["design"]["min_annular_velocity_m_s"] * self.annulus_area_m2() * 60_000.0

    def min_flow_rate_l_min(self) -> float:
        """Operational floor Q_min (with the hole-cleaning safety factor)."""
        return self.min_flow_rate_calc_l_min() * self.p["design"]["safety_factor"]["hole_cleaning"]

    def annular_loss_mpa(self, flow_l_min: float, md_m: float) -> float:
        """Laminar Bingham annular friction loss over a measured length."""
        f = self.p["fluid"]
        gap = self.hole_d - self.p["drillstring"]["drill_pipe"]["od_m"]
        v = flow_l_min / 60_000.0 / self.annulus_area_m2()
        grad_pa_m = 48 * f["plastic_viscosity_pa_s"] * v / gap ** 2 + 6 * f["yield_point_pa"] / gap
        return grad_pa_m * md_m / 1e6

    def ecd_kg_m3(self, flow_l_min: float, tvd: float, md_m: float, backpressure_mpa: float = 0.0) -> float:
        """ECD = ρ_mud + (ΔP_ann + P_backpressure) / (g · TVD)."""
        dp = self.annular_loss_mpa(flow_l_min, md_m) + backpressure_mpa
        return self.mud_density + dp * 1e6 / (self.g * tvd)

    def mpd_backpressure_mpa(self, target_ecd: float, ecd: float, tvd: float) -> float:
        """Surface backpressure needed to raise the ECD to a target."""
        return (target_ecd - ecd) * self.g * tvd / 1e6

    # ---------- reference trajectory (report B.3.1) ----------
    def md_at_tvd(self, tvd: float) -> float:
        """Measured depth of the build-and-hold reference trajectory."""
        t = self.p["trajectory"]
        kop = t["kop_tvd_m"]
        if tvd <= kop:
            return tvd
        build_rate = math.radians(t["build_rate_deg_per_30m"]) / 30.0      # rad/m
        radius = 1.0 / build_rate
        hold = math.radians(t["hold_inclination_deg"])
        build_tvd = radius * math.sin(hold)
        if tvd <= kop + build_tvd:
            return kop + radius * math.asin((tvd - kop) / radius)
        return kop + radius * hold + (tvd - kop - build_tvd) / math.cos(hold)

    def inclination_deg_at_md(self, md: float) -> float:
        """Inclination of the reference trajectory at a measured depth."""
        t = self.p["trajectory"]
        kop = t["kop_tvd_m"]
        if md <= kop:
            return 0.0
        return min(t["hold_inclination_deg"], t["build_rate_deg_per_30m"] * (md - kop) / 30.0)

    def tvd_at_md(self, md: float) -> float:
        """True vertical depth of the reference trajectory at a measured depth (inverse of md_at_tvd)."""
        t = self.p["trajectory"]
        kop = t["kop_tvd_m"]
        if md <= kop:
            return md
        build_rate = math.radians(t["build_rate_deg_per_30m"]) / 30.0
        radius = 1.0 / build_rate
        hold = math.radians(t["hold_inclination_deg"])
        build_md = hold * radius
        if md <= kop + build_md:
            return kop + radius * math.sin((md - kop) / radius)
        return kop + radius * math.sin(hold) + (md - kop - build_md) * math.cos(hold)

    def vertical_section_at_md(self, md: float) -> float:
        """Horizontal displacement (vertical section) of the reference trajectory at a measured depth."""
        t = self.p["trajectory"]
        kop = t["kop_tvd_m"]
        if md <= kop:
            return 0.0
        radius = 1.0 / (math.radians(t["build_rate_deg_per_30m"]) / 30.0)
        hold = math.radians(t["hold_inclination_deg"])
        build_md = hold * radius
        if md <= kop + build_md:
            return radius * (1.0 - math.cos((md - kop) / radius))
        return radius * (1.0 - math.cos(hold)) + (md - kop - build_md) * math.sin(hold)

    def total_depth_md(self) -> float:
        """MD at the target TVD."""
        return self.md_at_tvd(self.p["well"]["target_depth_tvd_m"])

    # ---------- circulating system pressure (standpipe) ----------
    def drillpipe_loss_mpa(self, flow_l_min: float, md_m: float) -> float:
        """Friction loss inside the drill pipe. Bingham laminar below Re 2100, else Fanning with Blasius."""
        if flow_l_min <= 0:
            return 0.0
        f = self.p["fluid"]
        d = self.p["drillstring"]["drill_pipe"]["id_m"]
        v = flow_l_min / 60_000.0 / (math.pi * d ** 2 / 4)
        re = self.mud_density * v * d / f["plastic_viscosity_pa_s"]
        if re < 2100:
            grad = 32 * f["plastic_viscosity_pa_s"] * v / d ** 2 + 16 * f["yield_point_pa"] / (3 * d)
        else:
            fanning = 0.079 / re ** 0.25
            grad = 2 * fanning * self.mud_density * v ** 2 / d
        return grad * md_m / 1e6

    def bit_pressure_drop_mpa(self, flow_l_min: float) -> float:
        """Nozzle pressure drop: ΔP = ρ q² / (2 Cd² TFA²)."""
        b = self.p["bit"]
        q = flow_l_min / 60_000.0
        return self.mud_density * q ** 2 / (2 * b["nozzle_cd"] ** 2 * b["nozzle_tfa_m2"] ** 2) / 1e6

    def standpipe_pressure_mpa(self, flow_l_min: float, md_m: float) -> float:
        """SPP = drill-pipe loss + bit nozzles + annulus (surface lines neglected). 0 without circulation."""
        if flow_l_min <= 0:
            return 0.0
        return (self.drillpipe_loss_mpa(flow_l_min, md_m) + self.bit_pressure_drop_mpa(flow_l_min)
                + self.annular_loss_mpa(max(flow_l_min, 0.0), md_m))
