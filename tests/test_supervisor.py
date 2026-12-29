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


# ---------- measurement limits ----------
from safety.supervisor import MeasurementLimit  # noqa: E402


def drilling_supervisor(clock, **meas):
    s = SafetySupervisor(
        limits={"rpm_sp": Limit(0, 200), "drill_enable": Limit(0, 1)},
        safe_setpoints={"rpm_sp": 0, "drill_enable": 0},
        watchdog_timeout_s=100, clock=clock, measurement_limits=meas)
    s.reset("test")
    return s


def test_torque_limit_follows_top_drive_envelope():
    lim = MeasurementLimit(max=36.0, max_power_kw=452.4)
    assert lim.bounds(rpm=60)[1] == 36.0                          # constant-torque regime
    assert lim.bounds(rpm=200)[1] == pytest.approx(21.6, abs=0.01)  # constant-power regime
    assert lim.bounds(rpm=None)[1] == 36.0


def test_measurement_trip_needs_persistence():
    c = FakeClock()
    s = drilling_supervisor(c, spp=MeasurementLimit(max=28.0, persist_s=2.0))
    assert s.check_measurements({"spp": 29.0}, dt=1.0) == []      # 1 s out: not yet
    assert not s.safe_state
    assert s.check_measurements({"spp": 29.0}, dt=1.0) == ["spp"]
    assert s.safe_state and "spp" in s.safe_reason


def test_isolated_spike_does_not_trip():
    c = FakeClock()
    s = drilling_supervisor(c, spp=MeasurementLimit(max=28.0, persist_s=2.0))
    s.check_measurements({"spp": 29.0})
    s.check_measurements({"spp": 20.0})                            # back in range: counter resets
    s.check_measurements({"spp": 29.0})
    assert not s.safe_state


def test_torque_trip_depends_on_rpm():
    c = FakeClock()
    s = drilling_supervisor(c, torque=MeasurementLimit(max=36.0, max_power_kw=452.4))
    s.limits["rpm_sp"].max_rate = None
    s.authorize({"rpm_sp": 60, "drill_enable": 1})
    s.check_measurements({"torque": 30.0})
    assert not s.safe_state                                        # 30 < 36 at 60 rev/min
    s.authorize({"rpm_sp": 200, "drill_enable": 1})
    s.check_measurements({"torque": 30.0})
    assert s.safe_state                                            # 30 > 21.6 at 200 rev/min


def test_warn_limit_logs_once_and_does_not_trip():
    c = FakeClock()
    s = drilling_supervisor(c, flow_in=MeasurementLimit(min=1200, action="warn", only_when_drilling=True))
    s.authorize({"rpm_sp": 0, "drill_enable": 1})
    for _ in range(3):
        assert s.check_measurements({"flow_in": 900}) == ["flow_in"]
    assert not s.safe_state
    assert sum(e.kind == "WARN" for e in s.events) == 1


def test_only_when_drilling_is_ignored_while_not_drilling():
    c = FakeClock()
    s = drilling_supervisor(c, flow_in=MeasurementLimit(min=1200, action="warn", only_when_drilling=True))
    s.authorize({"rpm_sp": 0, "drill_enable": 0})
    assert s.check_measurements({"flow_in": 0}) == []


def test_missing_measurement_is_ignored():
    c = FakeClock()
    s = drilling_supervisor(c, spp=MeasurementLimit(max=28.0))
    assert s.check_measurements({}) == []


def test_invalid_action_is_rejected():
    with pytest.raises(ValueError):
        MeasurementLimit(max=1, action="shutdown")


def test_link_watchdog_trips_after_timeout():
    sup = SafetySupervisor(limits={}, safe_setpoints={}, watchdog_timeout_s=5.0, link_timeout_s=3.0)
    sup.reset()
    assert sup.check_link(2.9) and not sup.safe_state
    assert not sup.check_link(3.1)
    assert sup.safe_state and "link" in sup.safe_reason


def test_link_timeout_defaults_to_watchdog():
    sup = SafetySupervisor(limits={}, safe_setpoints={}, watchdog_timeout_s=3.0)
    sup.reset()
    assert sup.check_link(3.0) and not sup.check_link(3.5)


def interlocked(clock):
    sup = make(clock)
    sup.drill_flow_min, sup.drill_hold_s = 1200.0, 5.0
    sup.reset()
    return sup


def test_drilling_interlock_holds_until_circulation_is_established():
    clock = FakeClock()
    sup = interlocked(clock)
    proposal = {"wob_sp": 20, "rpm_sp": 60, "drill_enable": 1}
    for flow in (0, 600, 1100, 1250, 1250, 1250, 1250):        # 4 s above Q_min: still held
        clock.t += 1
        sup.heartbeat()
        sup.check_measurements({"flow_in": flow})
        out = sup.authorize(proposal)
        assert out["drill_enable"] == 0 and out["wob_sp"] == 0 and out["rpm_sp"] > 0   # rotation allowed
    clock.t += 1
    sup.check_measurements({"flow_in": 1250})
    out = sup.authorize(proposal)
    assert out["drill_enable"] == 1 and out["wob_sp"] == 5       # released; WOB ramps from 0
    assert [e.kind for e in sup.events].count("INTERLOCK") == 1


def test_interlock_is_a_start_gate_and_rearms_after_reset():
    clock = FakeClock()
    sup = interlocked(clock)
    proposal = {"wob_sp": 20, "rpm_sp": 60, "drill_enable": 1}
    for _ in range(6):
        clock.t += 1
        sup.heartbeat()
        sup.check_measurements({"flow_in": 1500})
        sup.authorize(proposal)
    clock.t += 1
    sup.heartbeat()
    sup.check_measurements({"flow_in": 900})                    # flow dips while drilling
    assert sup.authorize(proposal)["drill_enable"] == 1        # not stopped by the gate (warning only, D-016)
    sup.trip("test")
    sup.reset()
    clock.t += 1
    sup.heartbeat()
    sup.check_measurements({"flow_in": 1500})
    assert sup.authorize(proposal)["drill_enable"] == 0        # re-armed: needs hold_s again
