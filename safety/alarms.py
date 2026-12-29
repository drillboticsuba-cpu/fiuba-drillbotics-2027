"""Event detectors for the supervisor.

They are kept separate from control on purpose: they detect and report; the
supervisor decides what to do (and Team C defines the thresholds).

Lesson learned from the first OpenLab prototype: when the pumps start, flow out
takes a while to match flow in. Comparing the instantaneous value triggers a
false kick/loss alarm in the first seconds. That is why the flow monitor has a
warm-up period and requires persistence.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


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
    """Detect torque oscillations consistent with stick-slip."""
    window_s: int = 5
    threshold_knm: float = 1.5        # peak-to-peak amplitude within the window
    _w: deque = field(default=None, init=False)

    def __post_init__(self):
        self._w = deque(maxlen=self.window_s)

    def update(self, torque_knm: float) -> bool:
        self._w.append(torque_knm)
        if len(self._w) < self._w.maxlen:
            return False
        return (max(self._w) - min(self._w)) > self.threshold_knm
