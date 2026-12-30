# Architecture

![Architecture](img/architecture.jpg)

## Two separate worlds

- **What we are given:** a Docker container with the OpenLab simulator and an OPC UA
  server whose signals have D-WIS names and units.
- **What we build:** an application that connects as an OPC UA client, on the same
  computer, without exposing anything to the internet.

## Layers of our application

| Layer | Folder | Responsibility | Team |
|---|---|---|---|
| 1. OPC UA + D-WIS interface | `interface/` | Connect, discover signals, subscribe, read and write; link probe and reconnection | D |
| 2. Data | `data/` | Units, UTC time, quality | D |
| 3a. Models | `models/` | Well, formation, hydraulics, drillstring and bit models (report Ch. 6) | A + B (+D) |
| 3b. Estimation and control | `control/` | Propose set-points | C (+A) |
| 4. Safety supervisor | `safety/` | Set-point and measurement limits, rate of change, loop and link watchdogs, safe state; alarm levels | D + C |
| 5. Logging | `logging_csv/` | CSV ≥ 1 Hz, UTC with milliseconds | D |
| 6. HMI | `hmi/` | What the operator sees and decides | E |
| Offline | `reporting/`, `edge_ai/` | End-of-Well report and Explain-This-Event, from the CSV only (read-only) | D |

All well, formation, fluid, drillstring and rig parameters live in one file,
[`config/well_gsj.yaml`](../config/well_gsj.yaml). The models, the safety-limit checks
and the report figures ([`docs/figures/make_figures.py`](figures/make_figures.py)) all
read it. Which limit comes from which document: [limits.md](limits.md).

Core rule: **control proposes, the supervisor authorizes.** No command reaches the
simulator without going through `SafetySupervisor.authorize()`.

## Startup sequence (`main.py`)

1. Connect to the endpoint (from `config/config.yaml`).
2. Browse the server and match each signal by name, unit and permissions.
   If a required one is missing, the system **does not start** and reports which one.
3. Subscribe to the measurements at `subscription_hz` (D-006; 0 = read them directly).
4. Write safe values (drilling off).
5. Release the safe state: with the HMI (`--hmi`) only the operator's RESET does it;
   without it (tests, CI) it is released automatically.
6. Loop at `loop_period_s`: probe the link → read → interpret (alarms, layer, CCS,
   MSE, SSI over every subscription sample) → check measurement limits → operating
   mode → propose → authorize → write → alarm levels → log.
7. On end, Ctrl+C or error: write the safe state again (if the server is reachable).

### When the OPC UA link fails (D-018)

Each cycle reads the server clock (`Server_ServerStatus_CurrentTime`) and logs the
round trip (`rtt_ms`). Any OPC UA / network error, or a server silent for more than
`link.timeout_s` (3 s), trips the supervisor. The loop keeps its schedule and logs a
row every cycle (`LINK_LOST`, CRITICAL) while it reconnects in the background:
rediscover, resubscribe, write the safe state again (`LINK_RESTORED`). The safe state
**stays latched**: only the operator releases it. CI tests this with real processes
(the link-loss drill kills and restarts the practice server mid-run).

### Operating modes (D-026)

`control/modes.py` is the state machine of report §7.2 (Figure 7.2). It decides what
the rig is doing and shapes the proposal; the supervisor still authorizes every
set-point and its latched safe state overrides any mode.

```
          operator reset                   on bottom + interlock released + rotating
  SAFE ─────────────────► OFF_BOTTOM ─────────────────────────────────► ROTARY_DRILLING
   ▲   (system starts      (approach:   ◄──── every 10 m MD (survey),      │  ▲  AKO only:
   │    here)               RPM first,         stand done (connection),    ▼  │  error > enter / < exit
   │                        then WOB)          persistent stick-slip    SLIDING_DRILLING
   │ any trip, from          │   ▲
   │ any mode                ▼   │ settle time / station valid
   │                  SURVEYING / CONNECTION   (chosen by the reason the bit came off bottom)
```

| Mode | WOB | RPM | Flow | Leaves when |
|---|---|---|---|---|
| SAFE | 0 | 0 | 1500 L/min | Operator reset |
| OFF_BOTTOM (approach) | 5 kN after RPM ≥ 48 | 60 rev/min | 1800 L/min | On bottom, interlock released, rotating |
| OFF_BOTTOM (unloading) | 0 | 0 | 1800 L/min | Unloaded → survey / connection / approach |
| ROTARY_DRILLING | Controller | Controller | Controller | Survey due, stand done, stick-slip > 30 s, AKO error > enter |
| SLIDING_DRILLING (AKO) | Controller | 0 | Controller | Error < exit, or 9 m slid |
| SURVEYING | 0 | 0 | 1500 L/min | Settle 10 s (and station valid) |
| CONNECTION | 0 | 0 | 0 (configurable) | Duration elapsed; off unless `stand_length_m` is set |

The active mode is logged every cycle in the CSV column `mode`. Parameters:
`modes` in `config/config.yaml` (provisional, Teams A and C). The steering error that
drives sliding comes from Team A's steering layer; until it exists, the machine stays
in rotary.

### Operator interface (D-009, D-027)

`python main.py --hmi` serves a local web page from the control loop's own process
(`hmi/`, standard library only, 127.0.0.1). Each cycle the loop publishes its CSV row to
`hmi/hub.py`, which adds what the screens need (TVD, vertical section, mud window at
the bit, torque cap, gain totalizer) and pushes it to the browsers (server-sent events).
Operator commands (RESET, SAFE-STOP, targets, alarm acknowledge) are validated by the
hub and **queued**; the loop applies them at the start of the next cycle **through the
supervisor**. The HMI never writes to OPC UA. Screens: persistent safe-stop bar,
Driller, Trajectory & surveys, Alarms & events (with Edge-AI explanations), Well control
& diagnostics, Connection health, End of Well. `docker compose up` runs the practice
plant, the loop and the HMI; `python -m hmi --replay <csv>` reviews a run read-only.

### Alarms (D-019)

Detectors, measurement limits and the link watchdog emit raw events every cycle.
`safety/alarm_manager.py` turns them into episodes with a level (INFO / WARNING /
CRITICAL, from `alarm_manager` in `config.yaml`) and a clear-time hysteresis, so a
flickering condition is one alarm, not one per second. The CSV has the highest
active level and the active alarms; the End-of-Well report rebuilds the chronology.

### After the run: EOW report and Edge-AI (D-020)

`reporting/eow.py` and `edge_ai/` work on the CSV only. Explain-This-Event answers
"why did this happen?" with JSON that cites exact CSV cells and window statistics,
and `verify_grounding()` re-reads the CSV to check every number. `edge_ai/` cannot
import the OPC UA client or the loop, so it can never actuate.

## What the 2027 guidelines (v1.2, 23/10/2026) require and where it is covered

| Requirement | Section | Where |
|---|---|---|
| Client of the dockerized OPC UA server with D-WIS | §7.2 | `interface/client.py` |
| Hard-coding node IDs is forbidden; verify read/write at startup | §7.2 | `interface/discovery.py` |
| CSV ≥ 1 Hz, UTC ISO-8601 with ms | §7.2 | `logging_csv/writer.py` |
| Document loop period and latencies | §7.2 | `python -m interface.latency` → `runs/latency.json` (probe RTT + step dead time, through the supervisor); `rtt_ms`/`read_ms` per cycle in the CSV |
| Modular design with APIs | §7.6 | folder structure |
| No secrets in repos, offline AI | §3 | `.gitignore`, `.env`, gitleaks in CI (`.gitleaks.toml`); `edge_ai/` runs offline on the CSV |

## Safety signals watched by the supervisor

Values and sources: [limits.md](limits.md).

| Signal | Check | Action | Report |
|---|---|---|---|
| Flow in vs. flow out | Kick (more comes out) or loss (less comes out), with warm-up after pump changes and persistence | Safe state | §3.4, Table 3.1 |
| Surface torque | Above the top-drive soft cap: 36 kN·m, then constant power with RPM | Safe state | §6.2, §6.5-2 |
| SPP | Above 28 MPa | Safe state | Table 6.2 |
| Flow in | Below Q_min (1200 L/min) while drilling | Warning | §6.5-4 |
| ECD | Outside [pore pressure, fracture/shoe limit] at the bit depth | Safe state | §3.4, §6.1 |
| Bit RPM | Stick-Slip Index ≥ 0.8 warning, ≥ 1.0 controller mitigates; surface-torque oscillation if bit RPM is not available | Event / mitigation | §3.3 |
| Loop heartbeat | No beat for 3 s | Safe state | §4.2 |
| Flow in before drilling | Below 1200 L/min, or for less than 5 s | Drilling held (interlock, start gate) | §6.5-4 |
| OPC UA link | Error, or server silent for 3 s; round trip above 250 ms is a warning | Safe state, reconnect, stay latched | §4.2, §7.2 |

To add: pit volume, hookload/overpull, MPD choke, DLS from surveys (see limits.md).
