"""Safety supervisor.

Golden rule of the architecture: the controller PROPOSES set-points and the
supervisor AUTHORIZES. No command reaches the simulator without passing here.

It does four things:
  1. Hard limits: clamps each set-point to [minimum, maximum].
  2. Rate of change: does not allow jumps larger than `max_rate` per second.
  3. Watchdog: if the loop stops "beating", it goes to safe state.
  4. Latched safe state: once triggered, it is only left through an explicit
     reset() by the operator (never on its own).

The real limits are defined by Teams A, B and C (see config/config.yaml).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Limit:
    min: float
    max: float
    max_rate: float | None = None  # units per second; None = no limit


@dataclass
class Event:
    t: float
    kind: str
    detail: str


@dataclass
class SafetySupervisor:
    limits: dict[str, Limit]
    safe_setpoints: dict[str, float]
    watchdog_timeout_s: float = 5.0
    clock: callable = time.monotonic
    events: list[Event] = field(default_factory=list)

    def __post_init__(self):
        self._last: dict[str, float] = dict(self.safe_setpoints)
        self._last_t: float | None = None
        self._heartbeat = self.clock()
        self.safe_state = True          # ALWAYS start in safe state
        self.safe_reason = "startup"

    # ---------- construction from config ----------
    @classmethod
    def from_config(cls, cfg: dict) -> "SafetySupervisor":
        lim = {k: Limit(**v) for k, v in cfg["limits"].items()}
        return cls(limits=lim, safe_setpoints=dict(cfg["safe_state"]),
                   watchdog_timeout_s=cfg.get("watchdog_s", 5.0))

    # ---------- watchdog ----------
    def heartbeat(self) -> None:
        """Called by the control loop on every cycle."""
        self._heartbeat = self.clock()

    def check_watchdog(self) -> bool:
        """Return True if the loop is alive; otherwise trigger safe state."""
        if self.clock() - self._heartbeat > self.watchdog_timeout_s:
            self.trip("watchdog: control loop not responding")
            return False
        return True

    # ---------- safe state ----------
    def trip(self, reason: str) -> None:
        if not self.safe_state:
            self._log("TRIP", reason)
        self.safe_state = True
        self.safe_reason = reason

    def reset(self, who: str = "operator") -> None:
        """Leave safe state: only by explicit action."""
        self._log("RESET", f"safe state released by {who}")
        self.safe_state = False
        self.safe_reason = ""
        self._last_t = None  # rate limiting restarts from safe values

    # ---------- command filtering ----------
    def authorize(self, proposed: dict[str, float]) -> dict[str, float]:
        """Take what the controller proposes and return what may be sent."""
        now = self.clock()
        self.check_watchdog()
        if self.safe_state:
            self._last = dict(self.safe_setpoints)
            self._last_t = now
            return dict(self.safe_setpoints)

        dt = 1.0 if self._last_t is None else max(1e-6, now - self._last_t)
        out: dict[str, float] = {}
        for name, value in proposed.items():
            lim = self.limits.get(name)
            if lim is None:
                self._log("REJECTED", f"{name}: set-point has no defined limit, not sent")
                continue
            v = min(lim.max, max(lim.min, float(value)))
            if v != value:
                self._log("CLAMPED", f"{name}: {value} -> {v} (limit {lim.min}..{lim.max})")
            prev = self._last.get(name, v)
            if lim.max_rate is not None:
                step = lim.max_rate * dt
                v = min(prev + step, max(prev - step, v))   # normal ramp: not logged as an event
            out[name] = v
        self._last.update(out)
        self._last_t = now
        return out

    def _log(self, kind: str, detail: str) -> None:
        self.events.append(Event(self.clock(), kind, detail))
