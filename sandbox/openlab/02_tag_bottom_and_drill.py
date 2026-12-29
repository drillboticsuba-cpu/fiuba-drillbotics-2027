"""Step 2 with OpenLab: tag bottom and drill with the same supervisor, limits and CSV as main.py.

The loop lives in sandbox/openlab/runner.py (tested with a fake simulator); this
script only logs in, prepares the OpenLab case and hands the simulation over.

Fixes over the team's first prototype (Colab notebook):
  1. TAG BOTTOM: the simulation starts with the bit 50 m above bottom; the
     prototype never lowered the string, so torque and ROP were 0.
  2. SET-POINT NAMES from the official "WOB Auto Driller" tutorial: SurfaceRPM,
     DesiredWOB + WOBAutoDriller, FlowRateIn, TopOfStringVelocity.
  3. FLOW ALARM with warm-up and persistence (pump start is not a kick).
  4. Limits, safe state and alarms from config/config.yaml, as in main.py.

NOT TESTED YET against OpenLab (requires credentials). On the first run check
the "active set-points" line and the units of DownholeECD. The trial account
allows ONE simulation at a time: the runner always stops it.

Run from the repo root:
    python sandbox/openlab/02_tag_bottom_and_drill.py --seconds 120
Then:
    python -m reporting.eow --csv runs/openlab_sandbox.csv --out runs/eow_openlab
    python -m edge_ai.explain --csv runs/openlab_sandbox.csv --all
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # to import from the repo root

from main import load_config  # noqa: E402
from sandbox.openlab._session import session  # noqa: E402
from sandbox.openlab.runner import run  # noqa: E402

TEMPLATE_CONFIG = "8cf23008-abd5-4bdf-95ad-9d760c2669d3"   # UUID of the web template used by the team
CASE_NAME = "Plantilla_UBA"     # name of the configuration already saved in the team's OpenLab account
START_ABOVE_BOTTOM_M = 50.0


def main():
    ap = argparse.ArgumentParser(description="OpenLab sandbox: tag bottom and drill under the supervisor")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--seconds", type=int, default=120, help="simulated seconds of drilling after tagging bottom")
    ap.add_argument("--wob-target", type=float, default=25.0,
                    help="controller WOB target in kN (conservative for a first run; the supervisor caps it)")
    ap.add_argument("--geopressure", action="store_true",
                    help="check ECD against the GSJ mud window (only if the OpenLab case is the GSJ well)")
    ap.add_argument("--csv", default="runs/openlab_sandbox.csv")
    args = ap.parse_args()

    cfg = load_config(args.config)
    s = session()
    try:
        config_id = s.configuration_id(CASE_NAME)
    except Exception:
        s.create_configuration(CASE_NAME, s.configuration_data(TEMPLATE_CONFIG))
        config_id = s.configuration_id(CASE_NAME)
    bottom = float(s.max_configuration_depth(config_id))
    sim = s.create_simulation(CASE_NAME, sim_name="Sandbox_UBA_tag_bottom",
                              initial_bit_depth=bottom - START_ABOVE_BOTTOM_M)
    run(sim, bottom, cfg, seconds=args.seconds, csv_path=args.csv,
        wob_target_kN=args.wob_target, geopressure=args.geopressure)
    print(f"CSV: {args.csv}  ->  python -m reporting.eow --csv {args.csv} --out runs/eow_openlab")


if __name__ == "__main__":
    main()
