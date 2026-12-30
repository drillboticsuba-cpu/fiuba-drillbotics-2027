# Drillbotics UBA · Autonomous drilling system

Team from the **Faculty of Engineering of the University of Buenos Aires (FIUBA)** at
**Drillbotics 2027**, virtual track (Mode V).

Our system connects as an **OPC UA client** to the server that Drillbotics provides
in **Docker** together with the **OpenLab** simulator, finds signals by their
**D-WIS** meaning (never by fixed identifiers) and sends no command without going
through a **safety supervisor**.

![Architecture](docs/img/architecture.jpg)

## Structure

```
config/        configuration without secrets (endpoint, signals, limits, alarms)
               and well_gsj.yaml: well, formation, drillstring and rig parameters
interface/     OPC UA client (subscriptions, link watchdog, reconnection),
               D-WIS signal discovery and latency measurement             (Team D)
data/          unit conversions                                          (Team D)
models/        well, hydraulics, drillstring and bit models (report Ch. 6) (A + B)
safety/        safety supervisor, alarm detectors and 3-level alarm manager (D + C)
logging_csv/   CSV run log, UTC time                                     (Team D)
reporting/     End-of-Well report from the run CSV                       (Team D)
edge_ai/       Explain-This-Event: read-only, grounded to the run CSV     (Team D)
control/       control logic: operating modes (modes.py) and a simple example   (Team C)
hmi/           operator interface: local web HMI served by `main.py --hmi`   (E + D)
sandbox/       tests with the direct OpenLab API (NOT the real system)
tests/         practice OPC UA server and automated tests
docs/          architecture, decisions, safety limits and how to contribute
docs/figures/  report figures generated from config/ and a run CSV
main.py        main loop
Dockerfile, docker-compose.yml   local stack: practice plant + control loop + HMI
```

## Installation

Requirements: **Git**, **Python 3.11 or later**, **Docker Desktop** (for the official
server once it is published) and VS Code with the Python extension.

```bash
git clone <repo-url>
cd drillbotics-uba
python -m venv .venv
# Windows: .venv\Scripts\activate     ·     Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```

## Getting started

Step-by-step checks for the team (automated tests and hands-on scenarios with the
HMI: drilling, safe-stop, kick, link loss): [`docs/testing-guide.md`](docs/testing-guide.md).

**1. Run the tests** (nothing else needed):

```bash
pytest
```

**2. Try the full loop against the practice server** (two terminals):

```bash
python -m tests.practice_server            # terminal 1: practice OPC UA server
python main.py --seconds 60                # terminal 2: our system
```

This produces `runs/drilling_timeseries.csv` and prints the supervisor events at
the end. The practice server computes ROP, torque, SPP, ECD and hookload with the
report's models for the synthetic GSJ well. Options:

```bash
python -m tests.practice_server --start-depth 1572.8      # start 0.55 m above the layer 1/2 contact
python -m tests.practice_server --influx-at 120           # influx (kick) of 400 L/min after 120 s
```

**Generate the report figures** (Fig. 6.1, Fig. 6.2b and the run telemetry for §10.2):

```bash
python docs/figures/make_figures.py --csv runs/drilling_timeseries.csv
```

They are saved in `runs/figures/`. Every number comes from `config/`, so the
figures always match what the system enforces.

**After a run** (everything is recomputed from the CSV):

```bash
python -m reporting.eow --csv runs/drilling_timeseries.csv       # End-of-Well report -> runs/eow/
python -m edge_ai.explain --csv runs/drilling_timeseries.csv --all --out runs/explanations.json
python -m edge_ai.explain --csv runs/drilling_timeseries.csv --event STICK_SLIP   # one event
```

The EOW report checks the CSV format (UTC ISO-8601 with ms, ≥ 1 Hz), and lists
KPIs, trips, the alarm chronology, maxima vs. limits, MSE vs. CCS per layer and the
OPC UA link statistics. Explain-This-Event writes JSON (schema in
`edge_ai/schema/`) whose numbers are checked against the CSV before it is saved.

**Measure latencies** against a running server (for the report, §7.2):

```bash
python -m interface.latency                  # -> runs/latency.json
```

It moves set-points (through the supervisor, drilling disabled): with the official
server, only with the operator's go-ahead.

**3. Operator interface (HMI)** — a local web page served by the control loop itself
(no Internet, nothing to install in the browser):

```bash
python -m tests.practice_server            # terminal 1
python main.py --hmi                       # terminal 2, then open http://127.0.0.1:8080
```

The system starts in the **safe state**: press **RESET** to release it (only the
operator does it), **SAFE-STOP** to stop at any moment. Six screens plus the
persistent safe-stop bar: Driller (bit position, trends, bit load, operator targets),
Trajectory & surveys, Alarms & events (acknowledge, Edge-AI explanations), Well control
& diagnostics (flow balance, gain, ECD window, shut-in checklist, stick-slip), Connection
health (OPC UA link, signals discovered) and End of Well. Keys 1–6 switch screens.
Every command goes through the safety supervisor; details in [`hmi/README.md`](hmi/README.md).

Or everything with Docker (practice plant + control loop + HMI):

```bash
mkdir -p runs
docker compose up --build                  # then open http://127.0.0.1:8080
```

Review a recorded run without the plant (read-only):

```bash
python -m hmi --replay runs/drilling_timeseries.csv --speed 10
```

**4. Try OpenLab (sandbox)**: see [`sandbox/openlab/README.md`](sandbox/openlab/README.md).

## Continuous integration

Every push to `main` and every pull request runs [GitHub Actions](.github/workflows/ci.yml):

| Job | What it checks |
|---|---|
| Backend · lint | `ruff check .` (rules in `ruff.toml`) |
| Backend · tests | `pytest` on Python 3.11, 3.12 and 3.13, with asyncua 3.x and 1.x |
| Backend · end-to-end | Starts the practice server, runs `python main.py --seconds 15`, checks the CSV, builds the figures, the EOW report and the event explanations, measures latencies, drives the operator HMI over HTTP (RESET, SAFE-STOP, EOW) and runs a link-loss drill (kills and restarts the server mid-run) |
| Docker · compose stack | Builds the image and runs `docker compose up` (practice plant + control loop + HMI), releases the safe state through the HMI and checks it reaches rotary drilling |
| Security · secret scan | [gitleaks](https://github.com/gitleaks/gitleaks) over the full git history, with the rules in `.gitleaks.toml` (includes OpenLab credentials) |

Test reports and the e2e run's CSV, reports and logs are attached to each run as artifacts.
The HMI is plain HTML/JS with no build step: its tests are in `tests/test_hmi.py`.

Run the same checks locally before pushing:

```bash
ruff check .
pytest
docker run --rm -v "$PWD:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --config /repo/.gitleaks.toml --redact
```

## Important rules

- **No secrets in the repo.** Credentials go in `.env` or the system keyring.
  `.env`, `config.local.yaml` and run CSVs are in `.gitignore`, and CI scans the whole
  history for secrets. If one was ever committed, rotate it: deleting the file is not enough.
- **Nothing of the real system on top of the OpenLab API.** That stays in `sandbox/`:
  the competition evaluates the connection via OPC UA + D-WIS (2027 guidelines, §7.2).
- **Every command goes through `safety/supervisor.py`** (the latency tool too).
  `edge_ai/` never sends commands: it cannot even import the OPC UA client (a test checks it).
- Limits come from the Phase I report §6.5 and Team A's test parameters; where they
  disagree, the report wins. Sources and pending confirmations: [`docs/limits.md`](docs/limits.md).
  Change a well parameter only in `config/well_gsj.yaml`: CI checks that the limits still match it.

## Status

- [x] Layered architecture and decisions (see `docs/`)
- [x] OPC UA client with D-WIS discovery, tested against the practice server
- [x] Safety supervisor, flow and torque alarms, CSV log, with tests
- [ ] Test against the official Docker image (pending publication)
- [x] Well, hydraulics, drillstring and bit models reproducing the report numbers, with tests
- [x] Supervisor checks measurements: torque envelope, SPP, low flow, ECD window, Stick-Slip Index
- [x] Report figures generated from the same parameters
- [ ] Limits confirmed by Teams A and B (see `docs/limits.md`) and final safe state (D-007)
- [x] OPC UA subscriptions at 5 Hz (direct read as fallback), link watchdog, reconnection with latched safe state
- [x] Latency measurement (probe round trip per cycle in the CSV, step response tool)
- [x] Alarm manager (INFO / WARNING / CRITICAL with hysteresis) and End-of-Well report
- [x] Edge-AI skeleton: Explain-This-Event, rule-based, JSON schema, grounding check
- [x] Secret scanning in CI
- [ ] Latencies measured on the official server
- [ ] Official CSV column template
- [x] CI with GitHub Actions: lint, tests, end-to-end run, link-loss drill and secret scan
- [x] Operating-mode state machine (approach, rotary, sliding, survey, connection; report §7.2)
- [x] Operator HMI: local web page, 6 screens + persistent safe-stop bar, commands through the supervisor
- [x] Docker compose stack (practice plant + control loop + HMI), local only
- [ ] HMI design review with Team E (Figma wireframes) and operator usability test

## References

- [Drillbotics 2027 Competition Guidelines v1.2](https://drillbotics.com/wp-content/uploads/2026/10/Drillbotics_2027_Competition_Guidelines_v1.2.pdf)
- [OpenLab · tutorials](https://openlab.app/tutorials/)
- [D-WIS · Semantic of Drilling Real-time Signals](https://d-wis.github.io/SemanticDrillingRTSignalsWeb.htm)
- [asyncua](https://opcua-asyncio.readthedocs.io/)
- [Open Source Drilling Community](https://github.com/Open-Source-Drilling-Community)
