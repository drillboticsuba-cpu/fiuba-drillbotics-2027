# hmi/ — Operator interface

Local web HMI for the driller, served by the control loop itself (decisions D-009, D-027).
Plain HTML/CSS/JS from the Python standard library: no build step, no framework,
nothing loaded from the Internet.

## Run

```bash
# Live, against the practice server (or the official one with --endpoint)
python -m tests.practice_server
python main.py --hmi                        # open http://127.0.0.1:8080

# Full stack with Docker (practice plant + control loop + HMI)
mkdir -p runs && docker compose up --build

# Against the official server from Docker
DRILLBOTICS_ENDPOINT=opc.tcp://host.docker.internal:<port>/<path> \
  docker compose up --build control --no-deps

# Review a recorded run, read-only
python -m hmi --replay runs/drilling_timeseries.csv --speed 10 [--loop]
```

Options: `--hmi-host`, `--hmi-port` (default `hmi:` in `config/config.yaml`),
`--auto-reset` (release the safe state at start, for unattended runs only).
With `--hmi` it runs until Ctrl+C / SIGTERM (or `--seconds N`), which stops gracefully and writes the safe state.

## Screens (report §9.5)

| Key | Screen | Content |
|---|---|---|
| — | Safe-stop bar (always visible) | Mode, safe-state cause, link, **SAFE-STOP** and **RESET** |
| 1 | Driller | Cutting speed strip (ROP, RPM, WOB, flow), bit position (MD, TVD, vertical section, off-bottom), bit load bars (axial WOB, torsional torque vs. cap at current RPM), envelopes, trends, operator targets |
| 2 | Trajectory & surveys | Plan vs. drilled path at equal scale, layers, shoe, target, survey stations |
| 3 | Alarms & events | ISA-18.2 list with acknowledge, journal, Edge-AI explanation per event |
| 4 | Well control & diagnostics | Flow in/out, gain totalizer, ECD in the mud window, shut-in checklist, stick-slip, rig state |
| 5 | Connection health | OPC UA link, watchdog, signals discovered (D-WIS) |
| 6 | End of Well | Generate the EOW report, download CSV |

Design follows ISA-101 (high-performance HMI): dark neutral background, grey normal
bands, colour only for abnormal states. Colour groups requested by the team: blue =
cutting speed, green = bit position, red = bit load.

## Commands

| Command | Effect | Rules |
|---|---|---|
| `safe_stop` | Supervisor trips to the safe state | Always accepted, one click |
| `reset` | Releases the safe state | Only from SAFE and with the link up; confirmation dialog |
| `targets` | WOB / RPM / flow targets of the controller | Validated against `limits:` |
| `ack` | Acknowledges an alarm | Acknowledgement is forgotten when the alarm clears |
| `zero_gain` | Zeroes the gain totalizer | — |

Commands are queued and applied by the loop at the next cycle **through the
supervisor**; the HMI never writes to the OPC UA server. The live loop starts in the
safe state and waits for the operator's RESET.

## API

`GET /api/state` (static info + history), `GET /api/stream` (server-sent events),
`POST /api/command` (JSON), `GET /api/eow`, `/api/eow.md`, `/api/explain?event=&time=`,
`/api/csv`, `/api/health`.

## Security

- Binds to 127.0.0.1; Docker publishes the port on 127.0.0.1 only.
- Commands require same origin and `application/json`, body ≤ 16 KB.
- Strict Content-Security-Policy (`default-src 'self'`), no inline scripts or styles.
- Replay mode is read-only (commands answer 403).

## Files

| File | Role |
|---|---|
| `hub.py` | Enriches each row, history, journal, surveys, command validation and queue |
| `server.py` | asyncio HTTP server, SSE, report endpoints |
| `__main__.py` | Replay of a recorded CSV |
| `static/` | `index.html`, `hmi.css`, `hmi.js`, `charts.js`, FIUBA logo |

Tests: `tests/test_hmi.py`.
