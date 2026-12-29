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
| `02_tag_bottom_and_drill.py` | Lowers the string to bottom, drills with the example controller and the supervisor, and saves `runs/openlab_sandbox.csv` |

```bash
python sandbox/openlab/01_connect.py
python sandbox/openlab/02_tag_bottom_and_drill.py
```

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

> `02_tag_bottom_and_drill.py` has **not been run against OpenLab yet**: the first
> person to try it should check the output of `current_setpoints()` and update
> this README with what they find.
