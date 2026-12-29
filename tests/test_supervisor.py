import pytest

from safety.supervisor import Limit, SafetySupervisor


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(clock):
    return SafetySupervisor(
        limits={"wob_sp": Limit(0, 100, max_rate=5), "rpm_sp": Limit(0, 180, max_rate=10), "drill_enable": Limit(0, 1)},
        safe_setpoints={"wob_sp": 0, "rpm_sp": 0, "drill_enable": 0},
        watchdog_timeout_s=3, clock=clock)


def test_starts_in_safe_state():
    c = FakeClock(); s = make(c)
    assert s.safe_state
    assert s.authorize({"wob_sp": 50, "rpm_sp": 120, "drill_enable": 1}) == {"wob_sp": 0, "rpm_sp": 0, "drill_enable": 0}


def test_clamps_to_limits():
    c = FakeClock(); s = make(c); s.reset("test")
    s.limits["wob_sp"].max_rate = None
    out = s.authorize({"wob_sp": 500})
    assert out["wob_sp"] == 100
    assert any(e.kind == "CLAMPED" for e in s.events)


def test_limits_rate_of_change():
    c = FakeClock(); s = make(c); s.reset("test")
    out1 = s.authorize({"rpm_sp": 120})          # starts from 0: first cycle dt=1 s
    assert out1["rpm_sp"] == pytest.approx(10)
    c.t += 1
    out2 = s.authorize({"rpm_sp": 120})
    assert out2["rpm_sp"] == pytest.approx(20)


def test_rejects_setpoints_without_limit():
    c = FakeClock(); s = make(c); s.reset("test")
    assert "flow_sp" not in s.authorize({"flow_sp": 2000})


def test_watchdog_triggers_safe_state():
    c = FakeClock(); s = make(c); s.reset("test")
    s.heartbeat()
    c.t += 10                                    # the loop stopped beating
    out = s.authorize({"wob_sp": 50})
    assert s.safe_state and "watchdog" in s.safe_reason
    assert out["wob_sp"] == 0


def test_safe_state_latched_until_reset():
    c = FakeClock(); s = make(c); s.reset("test")
    s.trip("kick")
    for _ in range(5):
        c.t += 1; s.heartbeat()
        assert s.authorize({"wob_sp": 50})["wob_sp"] == 0
    s.reset("operator")
    assert not s.safe_state
