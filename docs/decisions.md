# Decision log (Team D)

| ID | Decision | Alternatives | Criterion | Status |
|---|---|---|---|---|
| D-003 | Python 3.11+ with `asyncua` | C#/.NET (OPC Foundation), MATLAB | Open source, zero cost, easy for other majors | Proposed |
| D-006 | OPC UA subscriptions at 5–10 Hz, direct read as fallback | Periodic read only | Latency and load | Proposed (today: direct read) |
| D-007 | Safe state: drilling OFF, WOB 0, RPM 0, minimum circulation | Stop rotation / keep circulating / pull off bottom | Well safety | **Pending with Team C** |
| D-008 | Deployment: Python virtual environment | Our own Docker container | Reproducibility on test day | Pending |
| D-009 | Communication to the dashboard | Same process / WebSocket / REST | Latency and simplicity for E | Pending with Team E |
| D-010 | Private repository on GitHub | FIUBA GitLab | Privacy (§3) | Adopted |
| D-011 | Folder `logging_csv` (not `logging`) | — | Do not shadow Python's `logging` module | Adopted |
| D-012 | Flow alarm with warm-up and persistence | Instantaneous difference | The first prototype raised a false alarm when starting the pumps | Adopted |
| D-013 | Code, file names and docs in English | Spanish | Consistency with D-WIS/OPC UA/OpenLab names and international readers | Adopted |

To add a decision: a new row with the next ID, in a pull request.
