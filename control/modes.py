"""Operating-mode state machine (report §7.2, Figure 7.2).

It decides WHAT the rig is doing (approach, rotary or sliding drilling, survey,
connection) and shapes the proposal for that mode. It does not replace the
safety supervisor: every proposal it returns still goes through
SafetySupervisor.authorize(), and the supervisor's latched safe state overrides
any mode.

Modes:

  SAFE              supervisor tripped (any limit, kick/loss, ECD window, loop or
                    link watchdog, operator safe-stop). Left only by an operator
                    reset, into OFF_BOTTOM. The system STARTS here.
  OFF_BOTTOM        approach: rotation first (approach RPM), then the approach WOB
                    once the authorized RPM reaches `rotation_before_weight` of it.
                    With a pending survey / connection / stick-slip recovery it
                    unloads instead (WOB 0, RPM 0, circulation kept).
  ROTARY_DRILLING   controller proposal (RSS, or AKO in rotary mode).
  SLIDING_DRILLING  AKO only: controller WOB with RPM 0, entered when the steering
                    error exceeds `slide.enter`, left below `slide.exit`
                    (hysteresis) or after `slide.max_length_m`.
  SURVEYING         WOB 0, RPM 0, circulation; the station is qualified after
                    `survey.settle_s` (or by `survey_ok` when surveys are read).
  CONNECTION        WOB 0, RPM 0, pumps at `connection.flow_Lmin` for
                    `connection.duration_s`. Off unless `stand_length_m` is set.

Transitions out of OFF_BOTTOM are chosen by the reason that brought the bit off
bottom (survey, connection, recovery), so SURVEYING and CONNECTION can never be
enabled at the same time. OFF_BOTTOM -> drilling requires the bit on bottom, the
supervisor's circulation interlock released (flow in >= Q_min for hold_s) AND
rotation established, so weight always goes on after rotation (also after a survey).

The active mode is logged every cycle in the CSV column `mode`.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

SAFE = "SAFE"
OFF_BOTTOM = "OFF_BOTTOM"
ROTARY = "ROTARY_DRILLING"
SLIDING = "SLIDING_DRILLING"
SURVEYING = "SURVEYING"
CONNECTION = "CONNECTION"
DRILLING_MODES = (ROTARY, SLIDING)

UNLOADED_WOB_KN = 0.5
UNLOADED_RPM = 1.0


@dataclass
class ModeManager:
    bha: str = "rss"                       # "rss" or "ako"
    tag_offset_m: float = 0.2              # bit within this distance of hole depth = on bottom
    approach: dict = field(default_factory=lambda: {"wob_sp": 5.0, "rpm_sp": 60.0, "flow_sp": 1800.0})
    rotation_before_weight: float = 0.8    # approach WOB only after RPM >= this fraction of approach RPM
    survey_interval_m: float = 10.0        # MD drilled between survey stations (§7.3: 10–13 m)
    survey_flow_Lmin: float = 1500.0
    survey_settle_s: float = 10.0
    stand_length_m: float | None = None    # None = no connections in the virtual case
    connection_flow_Lmin: float = 0.0
    connection_s: float = 60.0
    slide_enter: float = 1.0               # steering error to start sliding (units of Team A's error)
    slide_exit: float = 0.3                # ... to go back to rotary (must be < slide_enter)
    slide_max_length_m: float = 9.0
    stick_slip_off_bottom_s: float = 30.0  # stick-slip persisting this long while drilling -> pick up
    mode: str = SAFE

    def __post_init__(self):
        if self.bha not in ("rss", "ako"):
            raise ValueError(f"bha must be 'rss' or 'ako', not {self.bha!r}")
        if self.slide_exit >= self.slide_enter:
            raise ValueError("slide.exit must be below slide.enter (hysteresis)")
        self.pending: str | None = None        # why the bit is going off bottom: survey | connection | recover
        self.last_survey_md: float | None = None
        self.last_stand_md: float | None = None
        self.slide_start_md: float | None = None
        self._in_mode_s = 0.0
        self._stick_slip_s = 0.0
        self.history: list[tuple[str, str]] = []   # (from, to)

    @classmethod
    def from_config(cls, cfg: dict) -> ModeManager:
        mc = cfg.get("modes", {})
        survey, conn, slide = mc.get("survey", {}), mc.get("connection", {}), mc.get("slide", {})
        defaults = cls.__dataclass_fields__
        return cls(
            bha=mc.get("bha", "rss"),
            tag_offset_m=mc.get("tag_offset_m", 0.2),
            approach=dict(mc.get("approach", defaults["approach"].default_factory())),
            rotation_before_weight=mc.get("rotation_before_weight", 0.8),
            survey_interval_m=survey.get("interval_m", 10.0),
            survey_flow_Lmin=survey.get("flow_Lmin", 1500.0),
            survey_settle_s=survey.get("settle_s", 10.0),
            stand_length_m=conn.get("stand_length_m"),
            connection_flow_Lmin=conn.get("flow_Lmin", 0.0),
            connection_s=conn.get("duration_s", 60.0),
            slide_enter=slide.get("enter", 1.0),
            slide_exit=slide.get("exit", 0.3),
            slide_max_length_m=slide.get("max_length_m", 9.0),
            stick_slip_off_bottom_s=mc.get("stick_slip_off_bottom_s", 30.0),
        )

    @property
    def drilling(self) -> bool:
        return self.mode in DRILLING_MODES

    # ---------- transitions ----------
    def update(self, *, safe: bool, m: dict, sent: dict, drill_released: bool, stick_slip: bool = False,
               dt: float = 1.0, steering_error: float | None = None,
               survey_ok: Callable[[], bool] | None = None) -> str:
        """Advance the machine one cycle and return the active mode.

        safe: supervisor latched safe state. m: this cycle's measurements (may be empty
        while the link is down). sent: set-points authorized last cycle.
        drill_released: supervisor circulation interlock passed.
        steering_error: deviation from plan from the steering layer (Team A); None = no sliding.
        survey_ok: optional check that the survey station is valid; default = settle time only.
        """
        self._in_mode_s += dt
        if safe:
            return self._go(SAFE)
        if self.mode == SAFE:                              # operator reset
            self.pending = None
            return self._go(OFF_BOTTOM)

        md = m.get("bit_depth")
        if md is not None:
            if self.last_survey_md is None:
                self.last_survey_md = md
            if self.last_stand_md is None:
                self.last_stand_md = md
        unloaded = sent.get("wob_sp", 0.0) <= UNLOADED_WOB_KN and sent.get("rpm_sp", 0.0) <= UNLOADED_RPM

        if self.drilling:
            self._stick_slip_s = self._stick_slip_s + dt if stick_slip else 0.0
            if md is not None and md - self.last_survey_md >= self.survey_interval_m:
                return self._off_bottom("survey")
            if md is not None and self.stand_length_m and md - self.last_stand_md >= self.stand_length_m:
                return self._off_bottom("connection")
            if self._stick_slip_s >= self.stick_slip_off_bottom_s:
                return self._off_bottom("recover")
            if self.mode == ROTARY and self._should_slide(steering_error):
                self.slide_start_md = md
                return self._go(SLIDING)
            if self.mode == SLIDING and self._slide_done(steering_error, md):
                return self._go(ROTARY)
            return self.mode

        if self.mode == OFF_BOTTOM:
            if self.pending is not None:
                if not unloaded:
                    return self.mode
                reason, self.pending = self.pending, None
                if reason == "survey":
                    return self._go(SURVEYING)
                if reason == "connection":
                    return self._go(CONNECTION)
                return self.mode                           # recover: unloaded, approach again
            if self._on_bottom(m) and drill_released and self._rotating(sent):
                if self._should_slide(steering_error):
                    self.slide_start_md = md
                    return self._go(SLIDING)
                return self._go(ROTARY)
            return self.mode

        if self.mode == SURVEYING:
            settled = self._in_mode_s >= self.survey_settle_s
            if settled and (survey_ok is None or survey_ok()):
                self.last_survey_md = md if md is not None else self.last_survey_md
                return self._go(OFF_BOTTOM)
            return self.mode

        if self.mode == CONNECTION:
            if self._in_mode_s >= self.connection_s:
                self.last_stand_md = md if md is not None else self.last_stand_md
                return self._go(OFF_BOTTOM)                # circulation re-established by the interlock
            return self.mode
        return self.mode

    # ---------- proposal for the active mode ----------
    def proposal(self, controller: dict | None, sent: dict) -> dict:
        """Shape the set-points for the active mode. `controller` is used only while drilling."""
        flow = self.approach["flow_sp"]
        unload = {"drill_enable": 0, "wob_sp": 0.0, "rpm_sp": 0.0, "flow_sp": flow}
        if self.mode == ROTARY:
            return dict(controller)
        if self.mode == SLIDING:
            return {**controller, "rpm_sp": 0.0}
        if self.mode == SURVEYING:
            return {**unload, "flow_sp": self.survey_flow_Lmin}
        if self.mode == CONNECTION:
            return {**unload, "flow_sp": self.connection_flow_Lmin}
        if self.mode == OFF_BOTTOM and self.pending is None:
            return {"drill_enable": 1, "rpm_sp": self.approach["rpm_sp"], "flow_sp": flow,
                    "wob_sp": self.approach["wob_sp"] if self._rotating(sent) else 0.0}
        return unload                                      # SAFE, or OFF_BOTTOM unloading

    # ---------- helpers ----------
    def _go(self, mode: str) -> str:
        if mode != self.mode:
            self.history.append((self.mode, mode))
            self.mode = mode
            self._in_mode_s = 0.0
            self._stick_slip_s = 0.0
        return self.mode

    def _off_bottom(self, reason: str) -> str:
        self.pending = reason
        return self._go(OFF_BOTTOM)

    def _rotating(self, sent: dict) -> bool:
        """Rotation established: authorized RPM at `rotation_before_weight` of the approach RPM."""
        return sent.get("rpm_sp", 0.0) >= self.rotation_before_weight * self.approach["rpm_sp"]

    def _on_bottom(self, m: dict) -> bool:
        bit, hole = m.get("bit_depth"), m.get("hole_depth")
        if bit is None:
            return False
        if hole is None:                                   # optional signal missing: assume on bottom
            return True
        return hole - bit <= self.tag_offset_m

    def _should_slide(self, err: float | None) -> bool:
        return self.bha == "ako" and err is not None and abs(err) > self.slide_enter

    def _slide_done(self, err: float | None, md: float | None) -> bool:
        if err is None or abs(err) < self.slide_exit:
            return True
        return md is not None and self.slide_start_md is not None and \
            md - self.slide_start_md >= self.slide_max_length_m
