"""Alarm manager: three severity levels with time hysteresis.

The detectors (safety/alarms.py), the measurement limits and the link watchdog
produce raw event names every cycle (KICK, SSI_WARNING, LIMIT_TORQUE,
LINK_LOST...). Shown raw, a condition that flickers around its threshold would
raise and clear an alarm every second. The manager turns them into alarm
*episodes*:

  - an alarm is RAISED the first cycle its event appears (the detectors already
    apply their own persistence before reporting);
  - it is CLEARED only after the event has been absent for `clear_s` of its
    level (hysteresis), so one flickering condition is one episode;
  - each episode is recorded once in `history` (for the End-of-Well report).

Levels (report §3.4 alarm philosophy, thresholds by Team C):
  CRITICAL  the supervisor trips to the safe state, or the hole/rig is at risk
  WARNING   the operator must look at it; drilling continues
  INFO      context for the log (operator reset, a clamped set-point...)

The level of each event comes from `alarm_manager` in config/config.yaml; an
event not listed there is INFO.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

LEVELS = ("INFO", "WARNING", "CRITICAL")


@dataclass
class AlarmRecord:
    name: str
    level: str
    raised_utc: str
    cleared_utc: str | None = None
    duration_s: float = 0.0
    occurrences: int = 1        # cycles the raw event was present during the episode


class AlarmManager:
    def __init__(self, severity: dict[str, str] | None = None, clear_s: dict[str, float] | None = None):
        self.severity = severity or {}
        for name, level in self.severity.items():
            if level not in LEVELS:
                raise ValueError(f"{name}: level must be one of {LEVELS}, not {level!r}")
        self.clear_s = {"INFO": 0.0, "WARNING": 5.0, "CRITICAL": 10.0, **(clear_s or {})}
        self.active: dict[str, AlarmRecord] = {}
        self.history: list[AlarmRecord] = []
        self._absent_for: dict[str, float] = {}

    @classmethod
    def from_config(cls, cfg: dict) -> AlarmManager:
        am = cfg.get("alarm_manager", {})
        severity = {}
        for level in LEVELS:
            for name in am.get(level.lower(), []):
                severity[name] = level
        return cls(severity, am.get("clear_s"))

    def level_of(self, name: str) -> str:
        return self.severity.get(name, "INFO")

    @property
    def highest(self) -> str:
        """Highest active level, or '' when nothing is active."""
        levels = [LEVELS.index(a.level) for a in self.active.values()]
        return LEVELS[max(levels)] if levels else ""

    def update(self, events: Iterable[str], dt: float, now_utc: str) -> list[tuple[str, str, str]]:
        """Feed this cycle's raw events. Returns the transitions: (RAISED|CLEARED, name, level)."""
        present = set(events)
        out = []
        for name in sorted(present):
            rec = self.active.get(name)
            self._absent_for[name] = 0.0
            if rec is None:
                rec = AlarmRecord(name, self.level_of(name), now_utc)
                self.active[name] = rec
                self.history.append(rec)
                out.append(("RAISED", name, rec.level))
            else:
                rec.occurrences += 1
                rec.duration_s += dt
        for name in sorted(set(self.active) - present):
            rec = self.active[name]
            self._absent_for[name] = self._absent_for.get(name, 0.0) + dt
            if self._absent_for[name] > self.clear_s.get(rec.level, 0.0):
                rec.cleared_utc = now_utc
                del self.active[name]
                out.append(("CLEARED", name, rec.level))
            else:
                rec.duration_s += dt
        return out
