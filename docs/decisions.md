# Decision log (Team D)

| ID | Decision | Alternatives | Criterion | Status |
|---|---|---|---|---|
| D-003 | Python 3.11+ with `asyncua` | C#/.NET (OPC Foundation), MATLAB | Open source, zero cost, easy for other majors | Proposed |
| D-006 | OPC UA subscriptions at 5–10 Hz, direct read as fallback | Periodic read only | Latency and load | Adopted: 5 Hz (`subscription_hz`; 0 = direct read). Measured on the practice server: probe p95 ≈ 3 ms; to measure on the official one |
| D-007 | Safe state: drilling OFF, WOB 0, RPM 0, minimum circulation | Stop rotation / keep circulating / pull off bottom | Well safety | **Pending with Team C** |
| D-008 | Deployment: Python virtual environment | Our own Docker container | Reproducibility on test day | Pending |
| D-009 | Communication to the dashboard | Same process / WebSocket / REST | Latency and simplicity for E | Pending with Team E |
| D-010 | Private repository on GitHub | FIUBA GitLab | Privacy (§3) | Adopted |
| D-011 | Folder `logging_csv` (not `logging`) | — | Do not shadow Python's `logging` module | Adopted |
| D-012 | Flow alarm with warm-up and persistence | Instantaneous difference | The first prototype raised a false alarm when starting the pumps | Adopted |
| D-013 | Code, file names and docs in English | Spanish | Consistency with D-WIS/OPC UA/OpenLab names and international readers | Adopted |
| D-014 | Where Team A's test parameters and the Phase I report disagree, the report (§6.5) wins | Test parameters / most conservative value | The test parameters call their limits preliminary; §6.5 has the calculations | Adopted, **pending confirmation by A and B** (docs/limits.md) |
| D-015 | Well and rig parameters in one YAML (`config/well_gsj.yaml`), read by models, tests and figures | Numbers in each script / notebook | One place to change, so figures and limits cannot drift apart | Adopted |
| D-016 | Measurement limits with persistence; low flow is a warning, not a trip | Instant trips on every limit | A noisy sample must not stop the run; stopping the pumps on low flow makes hole cleaning worse | Adopted |
| D-017 | SSI from bit RPM normalized by surface RPM; surface-torque oscillation (detrended) as fallback | Raw formula / plain peak-to-peak torque | An RPM or WOB ramp from the controller must not look like stick-slip | Adopted |
| D-018 | Link watchdog: a server-clock probe every cycle; silent for > `link.timeout_s` (3 s) or any OPC UA error -> trip; reconnect in the background (rediscover + resubscribe), write the safe state again and stay latched | Rely on asyncua's own keep-alive / stop the program / resume automatically | The loop keeps logging at 1 Hz during the outage; resuming on its own after an outage is unsafe: only the operator releases it | Adopted |
| D-019 | Alarm manager with 3 levels (INFO / WARNING / CRITICAL) and clear-time hysteresis per level; levels in `config.yaml` | Show raw detector events | A condition flickering around its threshold is one episode, not one alarm per second (alarm flooding) | Adopted, **levels and times pending with Team C** |
| D-020 | Edge-AI as a read-only layer over the run CSV: rule-based Explain-This-Event, JSON schema, every cited number verified against the CSV | A language model that reads live signals / commands | Explanations that cannot invent data and an AI that can never actuate; a model can later reword `explanation` only | Adopted (skeleton) |
| D-021 | Secret scanning with the gitleaks Docker image (pinned v8.30.1), full history, custom OpenLab rules | gitleaks-action (license for organizations) / GitHub secret scanning only | Free, the same command locally and in CI, catches the credentials this project uses | Adopted |
| D-022 | Discovery skips namespace 0 | Browse the whole address space | The standard `Server` object has thousands of nodes and no process signals; discovery (and each reconnection) went from ~1.5 s to ~0.2 s | Adopted, **to confirm with the official server** |
| D-023 | The OpenLab sandbox reuses main.py's supervisor config, interpreter, alarm manager and CSV row, on simulated time | Its own limits and loop (first prototype) | Lessons from OpenLab must carry over to the real system; HTTP latency must not distort ramps or the 1 Hz log | Adopted; **first OpenLab run pending** |
| D-024 | Drilling interlock in the supervisor: drilling (enable + WOB) is held until flow in ≥ Q_min (1200 L/min) for 5 s; start gate only, re-armed after a trip or reset | Let the controller decide / stop drilling on any low-flow sample | The baseline run enabled drilling while the pumps were ramping (676 L/min); circulation must be established before weight on bit, but stopping on low flow mid-run worsens hole cleaning (D-016) | Adopted |
| D-025 | Formation, CCS and mud window evaluated at TVD from the reference trajectory (MD -> TVD); the practice server uses the report models (bit model, Bingham/Fanning hydraulics, soft-string torque) | MD taken as TVD / toy physics | Below the KOP (1200 m) MD and TVD differ (layer 2 top: 1550 m TVD = 1573.35 m MD); test results must be engineering numbers for the synthetic well | Adopted; nozzle TFA and friction factor are **assumptions pending Team B** |

To add a decision: a new row with the next ID, in a pull request.
