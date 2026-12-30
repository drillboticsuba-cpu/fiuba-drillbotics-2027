# Testing guide

How to check that the system works, step by step. Everything runs on your own
laptop against the **practice server** (`tests/practice_server.py`): a local OPC UA
server that simulates the rig with the report's models.

The well is Team A's **"Test Parameters — Synthetic Well GSJ" v1.0**, loaded in
`config/well_gsj.yaml`: casing shoe at 1200 m TVD, target at 2600 m TVD and four layers
(Upper Bajo Barreal, Lower Bajo Barreal, Castillo / Mina El Carmen, D-129), each with
its rock strength, pore pressure and fracture gradient.

**No credentials are needed.** The practice server runs on your laptop
(`opc.tcp://127.0.0.1:4840`) with no user or password, and nothing here connects to
OpenLab or to the official Drillbotics server.

Commands are for Ubuntu / Linux. On Windows use `python` instead of `python3` and
`.venv\Scripts\activate` instead of `source .venv/bin/activate`.

## 0. Setup (first time only)

```bash
cd fiuba-drillbotics-2027
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

In **every new terminal**, go to the repo folder and activate the environment first:

```bash
cd fiuba-drillbotics-2027
source .venv/bin/activate        # the prompt now starts with (.venv)
```

## 1. Automated tests

One command, about 2 minutes. The tests start their own practice server, so you do not
need to run it yourself.

```bash
pytest
```

Expected: every test `passed`, none `failed`.

To run only one part:

| Command | What it checks |
|---|---|
| `pytest tests/test_supervisor.py` | Safety supervisor: limits, safe state, interlock |
| `pytest tests/test_alarms.py tests/test_alarm_manager.py` | Kick, loss, stick-slip and other alarms |
| `pytest tests/test_modes.py` | Operating modes (approach, rotary, sliding, survey, connection) |
| `pytest tests/test_interface.py` | OPC UA: discovery, set-points, link loss and reconnection |
| `pytest tests/test_hmi.py` | Operator interface: commands, security, live loop |
| `pytest tests/test_mechanics.py tests/test_well.py tests/test_units.py` | Engineering models and units |
| `pytest tests/test_csv.py tests/test_eow.py tests/test_figures.py` | CSV log, End-of-Well report, figures |
| `pytest tests/test_edge_ai.py` | Edge-AI event explanations |
| `pytest tests/test_config_consistency.py` | Config values are consistent with the report |

Add `-v` to see each test name, and `-x` to stop at the first failure.

## 2. Hands-on test with the HMI

Use two terminals, both with the environment activated.

```bash
python -m tests.practice_server        # terminal 1: wait for "Practice server at ..."
python main.py --hmi                   # terminal 2: wait for "HMI at http://127.0.0.1:8080"
```

Open **http://127.0.0.1:8080** in the browser. To finish, press `Ctrl+C` in terminal 2
and then in terminal 1.

### Test A: normal drilling

1. The page opens in **SAFE** (red bar at the top). Nothing moves yet.
2. Press **RESET** and confirm.
3. Expected: the mode goes to OFF_BOTTOM. After a few seconds, when circulation is
   established, it goes to ROTARY_DRILLING. Depth increases, and ROP, RPM, WOB and
   torque show values.
4. Check screen **2 · Trajectory**: the bit (dot) moves down along the planned path.

### Test B: SAFE-STOP

1. While drilling, press **SAFE-STOP**.
2. Expected: the bar turns red right away, the mode is SAFE, and the cause is
   "operator safe-stop (HMI)". It appears on screen **3 · Alarms & events**.
3. Press **RESET** again to continue.

### Test C: operator targets

1. On screen **1 · Driller**, change WOB, RPM or flow in the targets form and press **Apply targets**.
2. Expected: the values follow the new targets, and the command appears in the
   command list on screen 3.
3. Try an invalid value (for example WOB 500). Expected: it is rejected with a message
   and nothing changes.

### Test D: kick (influx)

1. Stop terminal 1 and start the server again with an influx after 2 minutes:
   ```bash
   python -m tests.practice_server --influx-at 120
   ```
2. Restart terminal 2 (`python main.py --hmi`), open the page and press **RESET**.
3. Expected after about 2 minutes:
   - a KICK alarm, and the system goes to SAFE by itself;
   - screen **4 · Well control** shows the flow-out vs. flow-in difference, the gain,
     and the shut-in checklist as ACTIVE;
   - the banner says "SAFE STATE LATCHED" with the cause.
4. On screen 3, acknowledge the alarm (**ACK**) and press **Explain** on the event.

### Test E: link loss

1. While drilling, stop the practice server (`Ctrl+C` in terminal 1).
2. Expected: within a few seconds the link shows DOWN on screen **5 · Connection** and
   the system goes to SAFE. **RESET is refused** while the link is down.
3. Start the server again (`python -m tests.practice_server`).
4. Expected: the link comes back, but the system **stays in SAFE** until the operator
   presses RESET.

### Test F: formation change

```bash
python -m tests.practice_server --start-depth 1572.8
```

The bit starts 0.55 m above the contact between layers 1 and 2. After RESET, the
lithology on screen 1 changes and the ROP and torque change with it.

### Test G: End of Well

On screen **6 · End of Well**, press **Generate from the run CSV**. Expected: a report with KPIs,
trips, the alarm chronology and maxima vs. limits. You can also download the run's
CSV there.

## 3. Reports from a finished run

Each run writes `runs/drilling_timeseries.csv`. With it:

```bash
python -m reporting.eow --csv runs/drilling_timeseries.csv                # report in runs/eow/
python -m edge_ai.explain --csv runs/drilling_timeseries.csv --all --out runs/explanations.json
python docs/figures/make_figures.py --csv runs/drilling_timeseries.csv    # figures in runs/figures/
python -m hmi --replay runs/drilling_timeseries.csv --speed 10            # replay in the HMI, read-only
```

## 4. Everything with Docker (optional)

If Docker is installed, this starts the practice server, the control loop and the HMI
together:

```bash
mkdir -p runs
docker compose up --build              # open http://127.0.0.1:8080 and press RESET
```

Stop it with `Ctrl+C`, then run `docker compose down`.

## Common problems

| Problem | Fix |
|---|---|
| `python: command not found` | Activate the environment (`source .venv/bin/activate`) or use `python3` |
| `No module named 'asyncua'` | The environment is not active, or `pip install -r requirements.txt` was not run |
| Browser: `ERR_CONNECTION_REFUSED` | `main.py --hmi` is not running; check terminal 2 for errors |
| `main.py` says it cannot connect | Start the practice server first (terminal 1) |
| `address already in use` | Another run is still open: close it, or use `--hmi-port 8081` |
| Nothing moves after opening the page | The system starts in SAFE on purpose: press RESET |
