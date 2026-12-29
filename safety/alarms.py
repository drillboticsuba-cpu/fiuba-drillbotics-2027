"""Event detectors for the supervisor.

They are kept separate from control on purpose: they detect and report; the
supervisor decides what to do (and Team C defines the thresholds).

Lesson learned from the first OpenLab prototype: when the pumps start, flow out
takes a while to match flow in. Comparing the instantaneous value triggers a
false kick/loss alarm in the first seconds. That is why the flow monitor has a
warm-up period and requires persistence.

Monitors and the Phase I report:
  FlowBalanceMonitor        kick / loss from flow in vs. flow out      (§3.4, Table 3.1)
  StickSlipMonitor          Stick-Slip Index from bit RPM              (§3.3; thresholds from Team A)
  TorqueOscillationMonitor  stick-slip proxy when bit RPM is not available
  GeopressureMonitor        ECD inside the mud window at the bit       (§3.4, §6.1)
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from models.well import WellModel


@dataclass
class FlowBalanceMonitor:
    """Detect a kick (more flows out than in) or a loss (less flows out)."""
    threshold_lpm: float = 180.0      # difference considered abnormal
    warmup_s: float = 60.0            # time for circulation to stabilize
    persist_s: float = 5.0            # consecutive seconds out of range before alarming
    flow_change_lpm: float = 100.0    # a larger flow change restarts the warm-up
    _since_change: float = field(default=0.0, init=False)
    _bad_for: float = field(default=0.0, init=False)
    _last_in: float | None = field(default=None, init=False)

    def update(self, flow_in_lpm: float, flow_out_lpm: float, dt: float = 1.0) -> str | None:
        """Return None, 'KICK' or 'LOSS'."""
        if self._last_in is None or abs(flow_in_lpm - self._last_in) > self.flow_change_lpm:
            self._since_change = 0.0      # pump flow changed: wait again
            self._bad_for = 0.0
        self._last_in = flow_in_lpm
        self._since_change += dt

        if self._since_change < self.warmup_s or flow_in_lpm <= 0:
            return None
        diff = flow_out_lpm - flow_in_lpm
        if abs(diff) > self.threshold_lpm:
            self._bad_for += dt
        else:
            self._bad_for = 0.0
        if self._bad_for >= self.persist_s:
            return "KICK" if diff > 0 else "LOSS"
        return None


@dataclass
class TorqueOscillationMonitor:
    """Detect torque oscillations consistent with stick-slip.

    The peak-to-peak amplitude is measured AFTER removing the straight-line
    trend of the window: a steady torque rise (the controller ramping WOB) is
    not an oscillation. With a flat trend it is plain peak-to-peak.
    """
    window_s: int = 5
    threshold_knm: float = 1.5        # peak-to-peak amplitude within the window, detrended
    _w: deque = field(default=None, init=False)

    def __post_init__(self):
        self._w = deque(maxlen=self.window_s)

    def update(self, torque_knm: float) -> bool:
        self._w.append(torque_knm)
        if len(self._w) < self._w.maxlen:
            return False
        n = len(self._w)
        x_mean, y_mean = (n - 1) / 2, sum(self._w) / n
        sxx = sum((i - x_mean) ** 2 for i in range(n))
        slope = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(self._w)) / sxx
        residual = [y - (y_mean + slope * (i - x_mean)) for i, y in enumerate(self._w)]
        return (max(residual) - min(residual)) > self.threshold_knm


@dataclass
class StickSlipMonitor:
    """Stick-Slip Index over a sliding window of downhole (bit) RPM samples:

        SSI = (RPM_max − RPM_min) / (2 · RPM_avg)

    0 = smooth rotation, >= warning = alert the operator, >= critical = full
    stick-slip: the controller mitigates (lower WOB, adjust RPM).

    The formula assumes a constant surface RPM. When the surface RPM is given,
    each sample is normalized by it (bit / surface), so an RPM ramp from the
    controller is not mistaken for an oscillation; with a constant surface RPM
    the result is exactly the formula above.
    """
    window: int = 10                  # samples
    warning: float = 0.8
    critical: float = 1.0
    ssi: float = field(default=0.0, init=False)
    _w: deque = field(default=None, init=False)

    def __post_init__(self):
        self._w = deque(maxlen=self.window)

    def update(self, bit_rpm: float, surface_rpm: float | None = None) -> str | None:
        """Return None, 'SSI_WARNING' or 'STICK_SLIP'."""
        if surface_rpm is not None and surface_rpm <= 1.0:   # not rotating: start over
            self._w.clear()
            self.ssi = 0.0
            return None
        self._w.append(bit_rpm / surface_rpm if surface_rpm else bit_rpm)
        avg = sum(self._w) / len(self._w)
        if len(self._w) < self._w.maxlen or avg <= 1e-6:
            self.ssi = 0.0
            return None
        self.ssi = (max(self._w) - min(self._w)) / (2 * avg)
        if self.ssi >= self.critical:
            return "STICK_SLIP"
        if self.ssi >= self.warning:
            return "SSI_WARNING"
        return None


@dataclass
class GeopressureMonitor:
    """Keeps the measured ECD inside the mud window at the bit depth.

    Below the pore-pressure equivalent density -> influx risk (kick); above the
    fracture limit (the lower of the local fracture gradient and the shoe limit)
    -> lost circulation risk. Bit depth is taken as TVD until a TVD signal is
    available (exact in the vertical section, conservative-ish when deviated).
    """
    well: WellModel
    persist_s: float = 5.0
    _bad_for: float = field(default=0.0, init=False)

    def update(self, depth_m: float, ecd_kg_m3: float, dt: float = 1.0) -> str | None:
        """Return None, 'KICK_RISK' or 'FRACTURE_RISK'."""
        pore = self.well.pore_eq_density(depth_m)
        frac = self.well.fracture_limit_eq_density(depth_m)
        if pore is None:                                       # cased hole or below TD
            self._bad_for = 0.0
            return None
        state = "KICK_RISK" if ecd_kg_m3 < pore else "FRACTURE_RISK" if ecd_kg_m3 > frac else None
        self._bad_for = self._bad_for + dt if state else 0.0
        return state if state and self._bad_for >= self.persist_s else None
