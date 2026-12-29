from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor


def test_no_false_alarm_when_pumps_start():
    """The first prototype's case: 1642 out vs 1800 L/min in when pumps start."""
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=60, persist_s=5)
    for _ in range(30):
        assert m.update(1800, 1642) is None


def test_detects_persistent_kick_after_warmup():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=10, persist_s=5)
    for _ in range(12):
        assert m.update(1800, 1800) is None
    res = [m.update(1800, 2100) for _ in range(6)]
    assert res[:4] == [None] * 4          # has not persisted 5 s yet
    assert "KICK" in res


def test_detects_loss():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=0, persist_s=3)
    m.update(1800, 1800)
    assert [m.update(1800, 1500) for _ in range(3)][-1] == "LOSS"


def test_isolated_spike_does_not_alarm():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=0, persist_s=3)
    m.update(1800, 1800)
    assert m.update(1800, 2200) is None
    assert m.update(1800, 1800) is None


def test_flow_change_restarts_warmup():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=10, persist_s=2)
    for _ in range(12):
        m.update(1800, 1800)
    for _ in range(5):
        assert m.update(2400, 1900) is None   # pumps went up: must wait


def test_torque_oscillation():
    m = TorqueOscillationMonitor(window_s=5, threshold_knm=1.5)
    assert not any(m.update(v) for v in [8.0, 8.2, 8.1, 8.3, 8.1])
    assert any(m.update(v) for v in [10.5, 6.2, 10.6, 6.3, 10.4])
