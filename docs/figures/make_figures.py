"""Report figures generated from the same data the system uses.

    python docs/figures/make_figures.py                       # well figures only
    python docs/figures/make_figures.py --csv runs/drilling_timeseries.csv

Figures (saved to --out, default runs/figures/):
  fig_6_1_geopressure_lithology.png   report Fig. 6.1, from config/well_gsj.yaml
  fig_6_2b_top_drive_envelope.png     report Fig. 6.2b, hardware envelope from the well
                                      file and the supervisor torque cap from config.yaml
  fig_10_2_run_telemetry.png          report §10.2, time-aligned telemetry from a run CSV

Because every number is read from config/, a change of a parameter or a limit
shows up in the figures the next time they are generated.
The schematic figures (6.2a rig, 6.3 BHA) are drawings and stay in Team A's notebook.
"""
from __future__ import annotations

import argparse
import csv
import sys
import textwrap
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")                      # no display needed (CI, servers)
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # import from the repo root

from main import load_config  # noqa: E402
from models.mechanics import TopDriveEnvelope  # noqa: E402
from models.well import WellModel  # noqa: E402
from safety.supervisor import MeasurementLimit  # noqa: E402

LAYER_COLORS = ["#D6DBDF", "#F9E79F", "#EDBB99", "#ABB2B9"]
STYLE = {"font.family": "serif", "font.size": 10, "axes.titlesize": 11, "axes.labelsize": 10}


def fig_geopressure(well: WellModel, out: Path) -> Path:
    """Fig. 6.1: lithology column, geopressure window with ECD, and UCS vs. CCS."""
    z = np.arange(well.shoe_tvd, well.td_tvd + 1, 1.0)
    pore = np.array([well.pore_eq_density(d) for d in z])
    frac = np.array([well.fracture_eq_density(d) for d in z])
    ecd = np.array([well.layer_at(d).target_ecd_kg_m3 for d in z])
    ucs = np.array([well.layer_at(d).ucs_mpa for d in z])
    ccs = np.array([well.ccs_mpa(d) for d in z])
    shoe_limit = well.p["fluid"]["shoe_frac_limit_eq_dens_kg_m3"]

    with plt.rc_context(STYLE):
        fig, (ax_l, ax_p, ax_m) = plt.subplots(1, 3, figsize=(12.5, 7.2), sharey=True,
                                               gridspec_kw={"width_ratios": [1.15, 2.35, 2.0], "wspace": 0.14})
        ax_l.set_ylim(well.td_tvd, well.shoe_tvd)
        ax_l.set_xlim(0, 1)
        ax_l.set_xticks([])
        ax_l.set_ylabel("True Vertical Depth, TVD [m RKB]", fontweight="bold")
        ax_l.set_title("Synthetic Lithology\n(Chubut Gr. Analog)", fontweight="bold")
        for layer, color in zip(well.layers, LAYER_COLORS, strict=False):
            ax_l.axhspan(layer.top_m, layer.bot_m, facecolor=color, edgecolor="black", linewidth=0.9)
            label = "\n".join(textwrap.wrap(layer.name, 18) + textwrap.wrap(f"({layer.lithology})", 18))
            ax_l.text(0.5, layer.mid_m, label, ha="center", va="center", fontsize=8, fontweight="bold")
        ax_l.axhline(well.shoe_tvd, color="black", linewidth=2.2)

        lo, hi = 900, 1850
        ax_p.set_xlim(lo, hi)
        ax_p.fill_betweenx(z, lo, pore, color="#3498DB", alpha=0.14)
        ax_p.fill_betweenx(z, pore, frac, color="#2ECC71", alpha=0.14, label="Safe Mud Window")
        ax_p.fill_betweenx(z, frac, hi, color="#E74C3C", alpha=0.14)
        ax_p.plot(pore, z, color="#1F618D", linewidth=2.2, label="Pore Pressure")
        ax_p.plot(frac, z, color="#B03A2E", linewidth=2.2, label="Fracture Gradient")
        ax_p.axvline(well.mud_density, color="#566573", linestyle="--", linewidth=1.4,
                     label=f"Static MW ({well.mud_density:,.0f} kg/m³)")
        ax_p.plot(ecd, z, color="#1E8449", linewidth=2.4, label="Operating ECD (Base / MPD)")
        ax_p.axvline(shoe_limit, color="#922B21", linestyle=":", linewidth=1.6,
                     label=f"Shoe Limit ({shoe_limit:,.0f} kg/m³)")
        ax_p.text(lo + 20, well.shoe_tvd + 175, "Kick\nZone", color="#1F618D", fontsize=8.5, fontweight="bold")
        ax_p.text(hi - 20, well.shoe_tvd + 175, "Fracture /\nLoss Zone", color="#B03A2E", fontsize=8.5,
                  fontweight="bold", ha="right")
        ax_p.set_xlabel("Equivalent Density [kg/m³]", fontweight="bold")
        ax_p.set_title("Geopressure Operating Window\n& Simulated ECD", fontweight="bold")

        ax_m.set_xlim(0, max(ccs) * 1.2)
        ax_m.plot(ucs, z, color="#D35400", linestyle="--", linewidth=2.0, label="UCS (Unconfined)")
        ax_m.plot(ccs, z, color="#5B2C6F", linewidth=2.3, label="CCS (Confined at Bit)")
        ax_m.fill_betweenx(z, ucs, ccs, color="#8E44AD", alpha=0.16, label="Confining Effect")
        ax_m.set_xlabel("Compressive Strength [MPa]", fontweight="bold")
        ax_m.set_title("Rock Mechanical Strength\n(Mohr–Coulomb Criterion)", fontweight="bold")

        for ax, ncol in ((ax_p, 2), (ax_m, 1)):
            for layer in well.layers[1:]:
                ax.axhline(layer.top_m, color="gray", linestyle="--", linewidth=0.6, alpha=0.6)
            ax.grid(True, linestyle=":", alpha=0.6)
            ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.11), ncol=ncol, fontsize=8.3)
        fig.suptitle("Figure 6.1 — Synthetic Layered-Lithology Baseline and Geopressure Window (RKB Datum)",
                     fontsize=12, fontweight="bold")
        return _save(fig, out / "fig_6_1_geopressure_lithology.png")


def fig_top_drive(well: WellModel, cfg: dict, out: Path) -> Path:
    """Fig. 6.2b: top-drive hardware envelope and the torque cap the supervisor enforces."""
    td = TopDriveEnvelope.from_well(well)
    cap = MeasurementLimit(**cfg["measurement_limits"]["torque"])
    rpm = np.linspace(1, td.max_rpm + 5, 500)
    hard = np.array([td.max_torque_at(r) for r in rpm])
    soft = np.array([cap.bounds(r)[1] for r in rpm])
    top = td.max_torque_kn_m * 1.25

    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(8.5, 6.2))
        ax.fill_between(rpm, 0, soft, color="#2ECC71", alpha=0.14, label="Continuous Operating Region")
        ax.fill_between(rpm, soft, hard, color="#F39C12", alpha=0.18, label="Safety Supervisor Buffer")
        ax.fill_between(rpm, hard, top, color="#E74C3C", alpha=0.10, label="Prohibited (Exceeds Top Drive)")
        ax.plot(rpm, hard, color="#922B21", linewidth=2.3,
                label=f"Hardware Limit ({td.max_torque_kn_m:.1f} kN·m / {td.power_kw:.0f} kW)")
        ax.plot(rpm, soft, color="#196F3D", linewidth=1.7, linestyle="--",
                label=f"Supervisor Trip Cap ({cap.max:.1f} kN·m / {cap.max_power_kw:.0f} kW)")
        ax.axvline(td.knee_rpm, color="#7F8C8D", linestyle=":", linewidth=1.2)
        rpm_cap = cfg["limits"]["rpm_sp"]["max"]
        ax.axvline(rpm_cap, color="#1B4F72", linestyle="-.", linewidth=1.2, label=f"RPM Set-Point Cap ({rpm_cap:.0f})")
        for r, offset in ((td.knee_rpm, (-70, 14)), (td.max_rpm, (-60, 32))):
            ax.scatter([r], [td.max_torque_at(r)], color="#78281F", s=40, zorder=5)
            ax.annotate(f"{r:.0f} rev/min\n{td.max_torque_at(r):.1f} kN·m", (r, td.max_torque_at(r)),
                        textcoords="offset points", xytext=offset, fontsize=8, fontweight="bold",
                        arrowprops={"arrowstyle": "-", "color": "#78281F", "lw": 0.8})
        ax.set_xlim(0, td.max_rpm + 5)
        ax.set_ylim(0, top)
        ax.set_xlabel("Top-Drive Rotational Speed [rev/min]", fontweight="bold")
        ax.set_ylabel("Surface Torque [kN·m]", fontweight="bold")
        ax.set_title("Figure 6.2b — Top-Drive Torque–Speed Operating Envelope", fontweight="bold")
        ax.grid(True, linestyle=":", alpha=0.6)
        ax.legend(loc="lower left", fontsize=7.8)
        return _save(fig, out / "fig_6_2b_top_drive_envelope.png")


# (column, label, unit) for each track of the telemetry figure; several columns share a track.
TRACKS = [
    ([("bit_depth_m", "Bit depth"), ("hole_depth_m", "Hole depth")], "Depth [m RKB]"),
    ([("wob_sp_kN", "WOB set-point")], "WOB [kN]"),
    ([("rpm_sp", "RPM set-point"), ("bit_rpm", "Bit RPM")], "RPM [rev/min]"),
    ([("torque_kNm", "Surface torque")], "Torque [kN·m]"),
    ([("spp_MPa", "SPP")], "SPP [MPa]"),
    ([("flow_in_Lmin", "Flow in"), ("flow_out_Lmin", "Flow out"), ("flow_sp_Lmin", "Flow set-point")], "Flow [L/min]"),
    ([("rop_mh", "ROP")], "ROP [m/h]"),
    ([("ecd_kgm3", "ECD")], "ECD [kg/m³]"),
    ([("ssi", "SSI")], "SSI [-]"),
]


def fig_run(csv_path: Path, cfg: dict, out: Path) -> Path:
    """§10.2: time-aligned telemetry of a run, with safe-state periods and limits."""
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"{csv_path} has no rows")
    t0 = _parse_time(rows[0]["time_utc"])
    t = np.array([(_parse_time(r["time_utc"]) - t0).total_seconds() for r in rows])

    def col(name):
        return np.array([float(r[name]) if r.get(name) not in (None, "") else np.nan for r in rows])

    tracks = [(series, label) for series, label in TRACKS if any(not np.isnan(col(c)).all() for c, _ in series)]
    limits = {
        "Torque [kN·m]": cfg["measurement_limits"]["torque"]["max"],
        "SPP [MPa]": cfg["measurement_limits"]["spp"]["max"],
        "WOB [kN]": cfg["limits"]["wob_sp"]["max"],
        "SSI [-]": cfg["alarms"]["ssi_warning"],
    }
    safe = np.array([r["state"] == "SAFE" for r in rows])

    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(len(tracks), 1, figsize=(11, 1.6 * len(tracks) + 1), sharex=True)
        axes = np.atleast_1d(axes)
        for ax, (series, label) in zip(axes, tracks, strict=True):
            for name, legend in series:
                ax.plot(t, col(name), linewidth=1.4, label=legend)
            if label in limits:
                ax.axhline(limits[label], color="#922B21", linestyle="--", linewidth=1.0, label="Limit")
            if safe.any():
                ax.fill_between(t, 0, 1, where=safe, transform=ax.get_xaxis_transform(),
                                color="#E74C3C", alpha=0.12, step="mid")
            ax.set_ylabel(label, fontsize=8.5)
            ax.grid(True, linestyle=":", alpha=0.6)
            ax.legend(loc="upper right", fontsize=7, ncol=3)
        axes[0].invert_yaxis()                     # depth grows downwards
        axes[0].ticklabel_format(axis="y", useOffset=False)
        axes[-1].set_xlabel("Elapsed time [s] (CSV time_utc, UTC)", fontweight="bold")
        fig.suptitle(f"Run telemetry — {csv_path.name} ({len(rows)} samples; shaded: safe state)",
                     fontsize=12, fontweight="bold")
        fig.tight_layout()
        return _save(fig, out / "fig_10_2_run_telemetry.png")


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _save(fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> list[Path]:
    ap = argparse.ArgumentParser(description="Generate the report figures from config/ and a run CSV")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--csv", help="run CSV (drilling_timeseries.csv) for the telemetry figure")
    ap.add_argument("--out", default="runs/figures")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    well = WellModel.from_yaml(cfg["well_model"])
    out = Path(args.out)
    paths = [fig_geopressure(well, out), fig_top_drive(well, cfg, out)]
    if args.csv:
        paths.append(fig_run(Path(args.csv), cfg, out))
    for p in paths:
        print("saved", p)
    return paths


if __name__ == "__main__":
    main()
