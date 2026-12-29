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
interface/     OPC UA client + D-WIS signal discovery                    (Team D)
data/          unit conversions                                          (Team D)
safety/        safety supervisor and alarm detectors                     (D + C)
logging_csv/   CSV run log, UTC time                                     (Team D)
control/       control logic; includes a simple example                  (Team C)
hmi/           operator interface                                        (Team E)
sandbox/       tests with the direct OpenLab API (NOT the real system)
tests/         practice OPC UA server and automated tests
docs/          architecture, decisions and how to contribute
main.py        main loop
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
the end.

**3. Try OpenLab (sandbox)**: see [`sandbox/openlab/README.md`](sandbox/openlab/README.md).

## Continuous integration

Every push to `main` and every pull request runs [GitHub Actions](.github/workflows/ci.yml):

| Job | What it checks |
|---|---|
| Backend · lint | `ruff check .` (rules in `ruff.toml`) |
| Backend · tests | `pytest` on Python 3.11, 3.12 and 3.13, with asyncua 3.x and 1.x |
| Backend · end-to-end | Starts the practice server, runs `python main.py --seconds 15` and checks the CSV |

Test reports and the e2e run's CSV and logs are attached to each run as artifacts.
The workflow has a commented `frontend` job ready for when `hmi/` gets a web app.

Run the same checks locally before pushing:

```bash
ruff check .
pytest
```

## Important rules

- **No secrets in the repo.** Credentials go in `.env` or the system keyring.
  `.env`, `config.local.yaml` and run CSVs are in `.gitignore`.
- **Nothing of the real system on top of the OpenLab API.** That stays in `sandbox/`:
  the competition evaluates the connection via OPC UA + D-WIS (2027 guidelines, §7.2).
- **Every command goes through `safety/supervisor.py`.**
- Limits, thresholds and safe state in `config/config.yaml` are **provisional** until
  Teams A, B and C define them.

## Status

- [x] Layered architecture and decisions (see `docs/`)
- [x] OPC UA client with D-WIS discovery, tested against the practice server
- [x] Safety supervisor, flow and torque alarms, CSV log, with tests
- [ ] Test against the official Docker image (pending publication)
- [ ] Final limits and safe state (A, B, C)
- [ ] OPC UA subscriptions at 5–10 Hz (today: direct read every cycle)
- [ ] Official CSV column template
- [x] CI with GitHub Actions: lint, tests and end-to-end run
- [ ] Dashboard (Team E)

## References

- [Drillbotics 2027 Competition Guidelines v1.2](https://drillbotics.com/wp-content/uploads/2026/10/Drillbotics_2027_Competition_Guidelines_v1.2.pdf)
- [OpenLab · tutorials](https://openlab.app/tutorials/)
- [D-WIS · Semantic of Drilling Real-time Signals](https://d-wis.github.io/SemanticDrillingRTSignalsWeb.htm)
- [asyncua](https://opcua-asyncio.readthedocs.io/)
- [Open Source Drilling Community](https://github.com/Open-Source-Drilling-Community)
