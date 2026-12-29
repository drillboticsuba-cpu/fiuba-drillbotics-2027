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
| 1. OPC UA + D-WIS interface | `interface/` | Connect, discover signals, read and write | D |
| 2. Data | `data/` | Units, UTC time, quality | D |
| 3. Estimation and control | `control/` | Propose set-points | C (+A) |
| 4. Safety supervisor | `safety/` | Limits, rate of change, watchdog, safe state | D + C |
| 5. Logging | `logging_csv/` | CSV ≥ 1 Hz, UTC with milliseconds | D |
| 6. HMI | `hmi/` | What the operator sees and decides | E |

Core rule: **control proposes, the supervisor authorizes.** No command reaches the
simulator without going through `SafetySupervisor.authorize()`.

## Startup sequence (`main.py`)

1. Connect to the endpoint (from `config/config.yaml`).
2. Browse the server and match each signal by name, unit and permissions.
   If a required one is missing, the system **does not start** and reports which one.
3. Write safe values (drilling off).
4. Release the safe state (in competition: operator confirmation).
5. Loop: read → detect alarms → propose → authorize → write → log.
6. On end, Ctrl+C or error: write the safe state again.

## What the 2027 guidelines (v1.2, 23/10/2026) require and where it is covered

| Requirement | Section | Where |
|---|---|---|
| Client of the dockerized OPC UA server with D-WIS | §7.2 | `interface/client.py` |
| Hard-coding node IDs is forbidden; verify read/write at startup | §7.2 | `interface/discovery.py` |
| CSV ≥ 1 Hz, UTC ISO-8601 with ms | §7.2 | `logging_csv/writer.py` |
| Document loop period and latencies | §7.2 | `PlantInterface.measure_latency()` (still to be used with the official server) |
| Modular design with APIs | §7.6 | folder structure |
| No secrets in repos, offline AI | §3 | `.gitignore`, `.env` |

## Safety signals watched by the supervisor

- **Flow in vs. flow out:** kick (more comes out) or loss (less comes out). With a
  warm-up period when the pumps change and persistence of several seconds, to avoid
  false alarms.
- **Torque:** peak-to-peak oscillation within a window → possible stick-slip.
- To add: pit volume, SPP, hookload.
