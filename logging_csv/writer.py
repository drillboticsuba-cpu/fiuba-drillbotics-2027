"""CSV run log.

2027 guidelines requirement (§7.2): CSV at 1 Hz minimum, UTC ISO-8601 time with
milliseconds. When the committee publishes the official template, its exact
columns are loaded here (COLUMNS) and nothing else in the code changes.

The folder is called logging_csv (not logging) so it does not shadow Python's
`logging` module.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

# Provisional until the official Drillbotics template is available.
COLUMNS = [
    "time_utc", "bit_depth_m", "hole_depth_m", "wob_kN", "rpm", "torque_kNm",
    "spp_MPa", "flow_in_Lmin", "flow_out_Lmin", "rop_mh", "hookload_kN",
    "bit_rpm", "ecd_kgm3",
    "wob_sp_kN", "rpm_sp", "flow_sp_Lmin",
    "layer", "ccs_MPa", "mse_MPa", "ssi",      # derived: formation layer at the bit, CCS, surface MSE, SSI
    "state", "mode", "event",                  # supervisor state (AUTO/SAFE), operating mode (control/modes.py)
    "alarm_level", "alarms",                   # highest active alarm level and active alarms (alarm manager)
    "rtt_ms", "link_age_s", "read_ms",         # OPC UA link: probe round trip, seconds since last answer, read time
]


def utc_now_iso() -> str:
    """Current UTC time, ISO-8601 with milliseconds and Z suffix."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class RunLogger:
    def __init__(self, path: str | Path, columns: list[str] | None = None):
        self.path = Path(path)
        self.columns = columns or COLUMNS
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "w", newline="", encoding="utf-8")
        self._w = csv.DictWriter(self._f, fieldnames=self.columns, extrasaction="ignore")
        self._w.writeheader()

    def write(self, row: dict, time_utc: str | None = None) -> None:
        row = dict(row)
        row.setdefault("time_utc", time_utc or utc_now_iso())
        self._w.writerow(row)
        self._f.flush()          # if the program dies, what was written stays on disk

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
