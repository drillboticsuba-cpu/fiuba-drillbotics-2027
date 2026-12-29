# OpenLab sandbox

Tests with the **direct OpenLab API** to learn how the simulator responds.
**This is not the real system**: the competition evaluates the connection via OPC UA + D-WIS.

## Setup

1. Create a trial account on OpenLab ("Create an Account" tutorial).
2. On live.openlab.app → User settings → **Generate Python login script**
   (creates a new API key and replaces the previous one).
3. Choose one option for the credentials:
   - **System keyring (recommended):** the first time you run a script, it asks for
     them and stores them.
   - **`.env` file** at the repo root (copy `.env.example`). It is in
     `.gitignore`: it is never committed.

## Scripts

| Script | What it does |
|---|---|
| `01_connect.py` | Connects and confirms the credentials work |
| `02_tag_bottom_and_drill.py` | Lowers the string to bottom and drills under the supervisor; saves `runs/openlab_sandbox.csv` |
| `runner.py` | The loop used by `02` (no `openlab` import: tested with a fake simulator in `tests/test_sandbox_openlab.py`) |

```bash
python sandbox/openlab/01_connect.py
python sandbox/openlab/02_tag_bottom_and_drill.py --seconds 120          # --wob-target 25, --geopressure
python -m reporting.eow --csv runs/openlab_sandbox.csv --out runs/eow_openlab
python -m edge_ai.explain --csv runs/openlab_sandbox.csv --all
```

## Aligned with main.py

The sandbox uses the same pieces as the real system, so what is learned here carries over:

- limits, measurement limits (torque envelope, SPP, low flow), safe state and watchdog from
  `config/config.yaml`; **every set-point goes through the supervisor**, tagging bottom included;
- the same interpreter (flow balance, stick-slip, layer, CCS, MSE), alarm manager and CSV
  columns as `main.py`, so the EOW report and Explain-This-Event work on its CSV.

What is different, and why:

| | main.py (OPC UA) | Sandbox (OpenLab API) |
|---|---|---|
| Time | Wall clock, loop every `loop_period_s` | **Simulated**: one `sim.step()` = 1 s. Supervisor ramps, watchdog and CSV timestamps follow it, so a slow HTTP step changes nothing |
| Stick-slip | SSI from bit RPM | No bit-RPM result in OpenLab: detrended surface-torque oscillation |
| ECD window | Checked if the server publishes ECD | Logged, but checked only with `--geopressure`: the gradients in `well_gsj.yaml` are the GSJ well's, not necessarily the OpenLab case's |
| Lowering the string | — | `TopOfStringVelocity` = 0.5 m/s while drilling is enabled, 0 otherwise (not a supervised set-point) |
| After a trip | Keeps running, latched | Logs 10 more seconds and stops (saves trial-account steps) |
| Measured WOB / RPM | Not published by the practice server | `WOB` (downhole) and `SurfaceRPM` results go to `wob_kN` / `rpm` |

**First run against OpenLab — check and write down here:**
1. the `active set-points:` line: SurfaceRPM, DesiredWOB, WOBAutoDriller and FlowRateIn applied;
2. the units of `DownholeECD` (assumed kg/m³) and `SurfaceRPM` (assumed rev/s);
3. that the bit reaches bottom in ~100 s (50 m at 0.5 m/s);
4. if the WOB target of 25 kN is too low for the case, raise it with `--wob-target` (the supervisor still caps it at 95.6 kN).

## What we learned from the first prototype (Colab notebook)

- **Tag bottom first.** The simulation starts with the bit 50 m above bottom;
  without lowering the string, torque and ROP are 0.
- **Set-point names.** Writing `setpoints.RPM` was not reflected in
  `current_setpoints()` (SurfaceRPM stayed at 0), and `DesiredWOB` needs
  `WOBAutoDriller = True`. We use the names from the official "WOB Auto Driller" tutorial.
  **Always check with `sim.current_setpoints()`.**
- **SI units:** flow in m³/s, rotation in rev/s, force in N, pressure in Pa.
  All conversions are in `data/units.py`.
- **Flow alarm:** when the pumps start, the return lags; comparing the instantaneous
  value gives false kick alarms.
- **Trial account limits:** 1 simultaneous simulation, 108,000 steps,
  10 saved simulations. Always close with `sim.stop()` (the scripts do it in a
  `finally`).
- **Installation:** `openlab` uses `pkg_resources`; if you get `No module named 'pkg_resources'`,
  install `setuptools<81` (already in `requirements.txt`).
- Terms of use: simulation and testing only; cite OpenLab if results are published.

> `02_tag_bottom_and_drill.py` has **not been run against OpenLab yet** (it is tested
> with a fake simulator). The first person to run it should go through the checklist above
> and update this README with what they find.
