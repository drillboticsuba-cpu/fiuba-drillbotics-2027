import pytest

from main import load_config
from safety.alarm_manager import AlarmManager


def mgr():
    return AlarmManager({"KICK": "CRITICAL", "SSI_WARNING": "WARNING"},
                        {"INFO": 0, "WARNING": 2, "CRITICAL": 3})


def test_raise_once_and_unknown_is_info():
    m = mgr()
    assert m.update(["KICK", "FOO"], 1, "t0") == [("RAISED", "FOO", "INFO"), ("RAISED", "KICK", "CRITICAL")]
    assert m.update(["KICK"], 1, "t1") == [("CLEARED", "FOO", "INFO")]   # INFO: no hysteresis
    assert m.highest == "CRITICAL"


def test_hysteresis_flicker_is_one_episode():
    m = mgr()
    for k in range(10):                          # present every other cycle: never clears
        m.update(["SSI_WARNING"] if k % 2 == 0 else [], 1, f"t{k}")
    assert len(m.history) == 1 and "SSI_WARNING" in m.active
    assert m.history[0].occurrences == 5


def test_clears_after_absent_for_clear_time():
    m = mgr()
    m.update(["SSI_WARNING"], 1, "t0")
    assert m.update([], 1, "t1") == [] and m.update([], 1, "t2") == []
    assert m.update([], 1, "t3") == [("CLEARED", "SSI_WARNING", "WARNING")]
    assert m.history[0].cleared_utc == "t3" and m.highest == ""
    m.update(["SSI_WARNING"], 1, "t4")           # new episode
    assert len(m.history) == 2


def test_info_clears_next_cycle():
    m = mgr()
    m.update(["RESET"], 1, "t0")
    assert m.update([], 1, "t1") == [("CLEARED", "RESET", "INFO")]


def test_invalid_level():
    with pytest.raises(ValueError):
        AlarmManager({"X": "SEVERE"})


def test_config_levels():
    m = AlarmManager.from_config(load_config())
    assert m.level_of("TRIP") == m.level_of("LINK_LOST") == m.level_of("KICK") == "CRITICAL"
    assert m.level_of("SSI_WARNING") == m.level_of("LIMIT_FLOW_IN") == "WARNING"
    assert m.level_of("CLAMPED") == "INFO"
