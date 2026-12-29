"""Operating-mode state machine (control/modes.py, report §7.2 Figure 7.2)."""
import pytest

from control.modes import CONNECTION, OFF_BOTTOM, ROTARY, SAFE, SLIDING, SURVEYING, ModeManager
from main import load_config

CTRL = {"drill_enable": 1, "wob_sp": 60.0, "rpm_sp": 120.0, "flow_sp": 1800.0}
DRILLING_SENT = {"drill_enable": 1, "wob_sp": 60.0, "rpm_sp": 120.0, "flow_sp": 1800.0}
UNLOADED = {"drill_enable": 0, "wob_sp": 0.0, "rpm_sp": 0.0, "flow_sp": 1800.0}


def step(mm, md=1250.0, hole=None, sent=None, safe=False, released=True, **kw):
    m = {"bit_depth": md, "hole_depth": md if hole is None else hole}
    return mm.update(safe=safe, m=m, sent=sent or DRILLING_SENT, drill_released=released, **kw)


def drilling(**kw) -> ModeManager:
    mm = ModeManager(**kw)
    step(mm)                      # SAFE -> OFF_BOTTOM (operator reset)
    step(mm)                      # on bottom + interlock released -> ROTARY
    assert mm.mode == ROTARY
    return mm


def test_starts_safe_and_reset_goes_off_bottom():
    mm = ModeManager()
    assert mm.mode == SAFE
    assert step(mm, safe=True) == SAFE
    assert step(mm) == OFF_BOTTOM


def test_approach_rotation_before_weight():
    mm = ModeManager()
    step(mm)
    p = mm.proposal(None, {"rpm_sp": 10.0})
    assert p["drill_enable"] == 1 and p["rpm_sp"] == 60.0 and p["wob_sp"] == 0.0
    assert mm.proposal(None, {"rpm_sp": 50.0})["wob_sp"] == 5.0


def test_drilling_needs_bottom_and_interlock():
    mm = ModeManager()
    step(mm)
    assert step(mm, released=False) == OFF_BOTTOM            # circulation not established yet
    assert step(mm, hole=1260.0) == OFF_BOTTOM               # bit 10 m off bottom
    assert step(mm, hole=1250.1) == ROTARY                   # within tag offset 0.2 m
    assert mm.proposal(CTRL, DRILLING_SENT) == CTRL


def test_missing_hole_depth_assumes_on_bottom():
    mm = ModeManager()
    sent = {"rpm_sp": 60.0}
    mm.update(safe=False, m={"bit_depth": 1250.0}, sent=sent, drill_released=True)
    assert mm.update(safe=False, m={"bit_depth": 1250.0}, sent=sent, drill_released=True) == ROTARY


def test_weight_after_rotation_when_resuming():
    mm = ModeManager()
    step(mm)
    assert step(mm, sent={"rpm_sp": 20.0, "wob_sp": 0.0}) == OFF_BOTTOM     # RPM still ramping up
    assert mm.proposal(CTRL, {"rpm_sp": 20.0})["wob_sp"] == 0.0
    assert step(mm, sent={"rpm_sp": 50.0, "wob_sp": 0.0}) == ROTARY


@pytest.mark.parametrize("from_mode_md", [1250.0, 1255.0])
def test_trip_from_any_mode_latches_safe(from_mode_md):
    mm = drilling()
    step(mm, md=from_mode_md)
    assert step(mm, safe=True) == SAFE
    assert step(mm, safe=True) == SAFE                       # stays until the supervisor is reset
    assert mm.proposal(CTRL, DRILLING_SENT)["wob_sp"] == 0.0


def test_survey_cycle_every_interval():
    mm = drilling(survey_interval_m=10.0, survey_settle_s=3.0)
    assert step(mm, md=1259.9) == ROTARY
    assert step(mm, md=1260.0) == OFF_BOTTOM and mm.pending == "survey"
    p = mm.proposal(CTRL, DRILLING_SENT)
    assert p["drill_enable"] == 0 and p["wob_sp"] == 0 and p["rpm_sp"] == 0 and p["flow_sp"] > 0
    assert step(mm, md=1260.0) == OFF_BOTTOM                 # still unloading (RPM ramping down)
    assert step(mm, md=1260.0, sent=UNLOADED) == SURVEYING
    assert mm.proposal(CTRL, UNLOADED)["flow_sp"] == 1500.0  # circulation kept during the survey
    for _ in range(2):
        assert step(mm, md=1260.0, sent=UNLOADED) == SURVEYING
    assert step(mm, md=1260.0, sent=UNLOADED) == OFF_BOTTOM  # qualified after settle time
    assert mm.last_survey_md == 1260.0 and mm.pending is None
    assert step(mm, md=1260.0, sent=UNLOADED) == OFF_BOTTOM  # rotation first...
    assert step(mm, md=1260.0, sent={"rpm_sp": 60.0, "wob_sp": 0.0}) == ROTARY   # ...then weight


def test_survey_waits_for_qualification():
    mm = drilling(survey_settle_s=1.0)
    step(mm, md=1260.0)
    step(mm, md=1260.0, sent=UNLOADED)
    assert mm.mode == SURVEYING
    for _ in range(5):
        assert step(mm, md=1260.0, sent=UNLOADED, survey_ok=lambda: False) == SURVEYING
    assert step(mm, md=1260.0, sent=UNLOADED, survey_ok=lambda: True) == OFF_BOTTOM


def test_connection_only_when_configured_and_never_with_survey():
    assert ModeManager().stand_length_m is None
    mm = drilling(stand_length_m=9.0, survey_interval_m=10.0, connection_s=2.0, connection_flow_Lmin=0.0)
    assert step(mm, md=1259.0) == OFF_BOTTOM and mm.pending == "connection"
    assert step(mm, md=1259.0, sent=UNLOADED) == CONNECTION   # chosen by the reason, not by the guards
    assert mm.proposal(CTRL, UNLOADED)["flow_sp"] == 0.0
    step(mm, md=1259.0, sent=UNLOADED)
    assert step(mm, md=1259.0, sent=UNLOADED) == OFF_BOTTOM
    assert mm.last_stand_md == 1259.0


def test_rss_never_slides():
    mm = drilling(bha="rss")
    assert step(mm, steering_error=5.0) == ROTARY


def test_ako_slide_with_hysteresis():
    mm = drilling(bha="ako", slide_enter=1.0, slide_exit=0.3)
    assert step(mm, steering_error=0.9) == ROTARY
    assert step(mm, steering_error=1.2) == SLIDING
    assert mm.proposal(CTRL, DRILLING_SENT)["rpm_sp"] == 0.0 and mm.proposal(CTRL, DRILLING_SENT)["wob_sp"] == 60.0
    assert step(mm, steering_error=0.6) == SLIDING            # inside the band: no chattering
    assert step(mm, steering_error=0.2) == ROTARY


def test_slide_ends_after_max_length():
    mm = drilling(bha="ako", slide_max_length_m=3.0)
    step(mm, md=1251.0, steering_error=2.0)
    assert mm.mode == SLIDING
    assert step(mm, md=1253.9, steering_error=2.0) == SLIDING
    assert step(mm, md=1254.0, steering_error=2.0) == ROTARY


def test_persistent_stick_slip_picks_up_off_bottom():
    mm = drilling(stick_slip_off_bottom_s=3.0)
    for _ in range(2):
        assert step(mm, stick_slip=True) == ROTARY
    assert step(mm, stick_slip=False) == ROTARY               # interrupted: counter restarts
    for _ in range(2):
        step(mm, stick_slip=True)
    assert step(mm, stick_slip=True) == OFF_BOTTOM and mm.pending == "recover"
    assert step(mm, sent=UNLOADED) == OFF_BOTTOM and mm.pending is None
    assert step(mm) == ROTARY                                 # rotation re-established


def test_invalid_configuration():
    with pytest.raises(ValueError):
        ModeManager(bha="motor")
    with pytest.raises(ValueError):
        ModeManager(slide_enter=0.3, slide_exit=0.5)


def test_from_repo_config():
    mm = ModeManager.from_config(load_config())
    assert mm.mode == SAFE and mm.bha == "rss"
    assert 10.0 <= mm.survey_interval_m <= 13.0
    assert mm.approach["flow_sp"] >= 1200                      # approach above Q_min (interlock)
    assert mm.survey_flow_Lmin >= 1200
