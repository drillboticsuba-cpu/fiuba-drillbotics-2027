"""Safety supervisor.

Golden rule of the architecture: the controller PROPOSES set-points and the
supervisor AUTHORIZES. No command reaches the simulator without passing here.

It does seven things:
  1. Hard limits: clamps each set-point to [minimum, maximum].
  2. Rate of change: does not allow jumps larger than `max_rate` per second.
  3. Measurement limits: if a measurement (torque, SPP, flow...) stays out of
     range for `persist_s`, it trips to safe state or raises a warning.
     The torque limit follows the top-drive envelope: constant up to the knee,
     then constant power (report §6.2, Fig. 6.2b).
  4. Watchdog: if the loop stops "beating", it goes to safe state.
  5. Link watchdog: if the OPC UA server has been silent for longer than
     `link_timeout_s`, it goes to safe state (check_link).
  6. Latched safe state: once triggered, it is only left through an explicit
     reset() by the operator (never on its own).
  7. Drilling interlock: drilling is enabled only after the measured flow in has
     stayed above Q_min for `hold_s` (circulation established before weight goes
     on the bit). It gates the start only: once drilling, low flow is a warning.

The limits come from the Phase I report §6.5 (see config/config.yaml and
docs/limits.md).
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field


@dataclass
class Limit:
    min: float
    max: float
    max_rate: float | None = None  # units per second; None = no limit


@dataclass
class MeasurementLimit:
    min: float | None = None
    max: float | None = None
    max_power_kw: float | None = None   # torque only: cap = min(max, P / ω), ω from the rpm set-point
    persist_s: float = 0.0              # seconds out of range before acting
    action: str = "trip"                # "trip" -> safe state · "warn" -> event only
    only_when_drilling: bool = False    # checked only while drilling is enabled

    def __post_init__(self):
        if self.action not in ("trip", "warn"):
            raise ValueError(f"action must be 'trip' or 'warn', not {self.action!r}")

    def bounds(self, rpm: float | None = None) -> tuple[float | None, float | None]:
        hi = self.max
        if self.max_power_kw is not None and rpm and rpm > 0:
            cap = self.max_power_kw / (rpm * 2 * math.pi / 60.0)      # kW / (rad/s) = kN·m
            hi = cap if hi is None else min(hi, cap)
        return self.min, hi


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
    measurement_limits: dict[str, MeasurementLimit] = field(default_factory=dict)
    link_timeout_s: float | None = None     # None = same as watchdog_timeout_s
    drill_flow_min: float | None = None     # drilling interlock: flow in [L/min] needed to enable drilling
    drill_hold_s: float = 0.0               # ... continuously, for this long
    clock: callable = time.monotonic
    events: list[Event] = field(default_factory=list)

    def __post_init__(self):
        self._last: dict[str, float] = dict(self.safe_setpoints)
        self._last_t: float | None = None
        self._heartbeat = self.clock()
        self.safe_state = True          # ALWAYS start in safe state
        self.safe_reason = "startup"
        self._out_for: dict[str, float] = {}   # seconds each measurement has been out of range
        self._warned: set[str] = set()
        self._flow_ok_for = 0.0                 # seconds the flow in has been above drill_flow_min
        self._drill_released = False            # interlock passed for the current drilling episode
        self._interlock_logged = False

    # ---------- construction from config ----------
    @classmethod
    def from_config(cls, cfg: dict, clock=time.monotonic) -> "SafetySupervisor":
        """`clock`: seconds for rate limits and watchdog (a simulator passes its simulated time)."""
        lim = {k: Limit(**v) for k, v in cfg["limits"].items()}
        meas = {k: MeasurementLimit(**v) for k, v in cfg.get("measurement_limits", {}).items()}
        lock = cfg.get("interlocks", {}).get("drilling", {})
        return cls(limits=lim, safe_setpoints=dict(cfg["safe_state"]),
                   watchdog_timeout_s=cfg.get("watchdog_s", 5.0), measurement_limits=meas,
                   link_timeout_s=cfg.get("link", {}).get("timeout_s"),
                   drill_flow_min=lock.get("flow_in_min"), drill_hold_s=lock.get("hold_s", 0.0), clock=clock)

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

    def check_link(self, age_s: float) -> bool:
        """`age_s` = seconds since the OPC UA server last answered. False (and trip) if too long."""
        timeout = self.link_timeout_s if self.link_timeout_s is not None else self.watchdog_timeout_s
        if age_s > timeout:
            self.trip(f"link: OPC UA server silent for {age_s:.1f} s (limit {timeout:.1f} s)")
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
        self._drill_released = False            # the drilling interlock is checked again

    @property
    def drill_released(self) -> bool:
        """True once the drilling interlock has passed for the current drilling episode."""
        return self.drill_flow_min is None or self._drill_released

    # ---------- measurement limits ----------
    @property
    def drilling(self) -> bool:
        return not self.safe_state and bool(self._last.get("drill_enable", 0))

    def check_measurements(self, measured: dict[str, float], dt: float = 1.0) -> list[str]:
        """Check measurements against their limits; call once per loop cycle.

        Returns the names of the limits violated (after persistence) in this call.
        A "trip" limit latches the safe state; a "warn" limit logs one WARN event
        per excursion.
        """
        flow = measured.get("flow_in")
        if self.drill_flow_min is not None:
            ok = flow is not None and flow >= self.drill_flow_min
            self._flow_ok_for = self._flow_ok_for + dt if ok else 0.0
        rpm = self._last.get("rpm_sp")
        violated = []
        for name, lim in self.measurement_limits.items():
            value = measured.get(name)
            lo, hi = lim.bounds(rpm)
            out = value is not None and (not lim.only_when_drilling or self.drilling) and (
                (lo is not None and value < lo) or (hi is not None and value > hi))
            if not out:
                self._out_for[name] = 0.0
                self._warned.discard(name)
                continue
            self._out_for[name] = self._out_for.get(name, 0.0) + dt
            if self._out_for[name] < lim.persist_s:
                continue
            violated.append(name)
            detail = f"{name} = {value:.2f} out of [{_fmt(lo)}, {_fmt(hi)}]"
            if lim.action == "trip":
                self.trip(f"measurement limit: {detail}")
            elif name not in self._warned:
                self._log("WARN", detail)
                self._warned.add(name)
        return violated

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
        self._drilling_interlock(out)
        self._last.update(out)
        self._last_t = now
        return out

    def _drilling_interlock(self, out: dict[str, float]) -> None:
        """Hold drilling (enable 0, WOB 0) until circulation is established."""
        if self.drill_flow_min is None or "drill_enable" not in out:
            return
        if not out["drill_enable"]:
            self._drill_released = False
            return
        if not self._drill_released and self._flow_ok_for >= self.drill_hold_s:
            self._drill_released = True
            self._interlock_logged = False
        if not self._drill_released:
            out["drill_enable"] = 0
            if "wob_sp" in out:
                out["wob_sp"] = 0.0
            if not self._interlock_logged:
                self._log("INTERLOCK", f"drilling held until flow in >= {self.drill_flow_min:g} L/min "
                                       f"for {self.drill_hold_s:g} s")
                self._interlock_logged = True

    def _log(self, kind: str, detail: str) -> None:
        self.events.append(Event(self.clock(), kind, detail))


def _fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:.2f}"
