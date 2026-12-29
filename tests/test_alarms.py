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


def test_torque_ramp_is_not_stick_slip():
    """The controller raising WOB makes torque climb steadily: no oscillation."""
    m = TorqueOscillationMonitor(window_s=5, threshold_knm=1.5)
    assert not any(m.update(10.0 + 0.9 * k) for k in range(20))          # +0.9 kN·m per second
    assert any(m.update(28.0 + 0.9 * k + (2.0 if k % 2 else -2.0)) for k in range(10))   # ramp + oscillation


# ---------- Stick-Slip Index ----------
import pytest  # noqa: E402

from models.well import WellModel  # noqa: E402
from safety.alarms import GeopressureMonitor, StickSlipMonitor  # noqa: E402


def test_ssi_formula_and_levels():
    m = StickSlipMonitor(window=4, warning=0.8, critical=1.0)
    assert [m.update(v) for v in [120, 120, 120, 120]][-1] is None
    assert m.ssi == 0.0
    m = StickSlipMonitor(window=4)
    assert [m.update(v) for v in [40, 200, 40, 200]][-1] is None             # SSI = 160 / 240 = 0.67
    assert m.ssi == pytest.approx(0.667, abs=1e-3)
    m = StickSlipMonitor(window=4)
    assert [m.update(v) for v in [12, 228, 12, 228]][-1] == "SSI_WARNING"    # SSI = 216 / 240 = 0.9


def test_ssi_full_stick_slip():
    m = StickSlipMonitor(window=4)
    assert [m.update(v) for v in [0, 240, 0, 240]][-1] == "STICK_SLIP"      # SSI = 240 / 240 = 1.0


def test_ssi_not_rotating_is_not_stick_slip():
    m = StickSlipMonitor(window=3)
    assert [m.update(0) for _ in range(3)][-1] is None
    assert [m.update(0, surface_rpm=0) for _ in range(3)][-1] is None


def test_ssi_ignores_a_surface_rpm_ramp():
    """Bit follows a 20 -> 110 rev/min ramp smoothly: raw SSI would be ~0.7."""
    m = StickSlipMonitor(window=10)
    ramp = [20 + 10 * i for i in range(10)]
    assert [m.update(r, surface_rpm=r) for r in ramp][-1] is None
    assert m.ssi == pytest.approx(0.0)


def test_ssi_normalized_equals_formula_at_constant_surface_rpm():
    m = StickSlipMonitor(window=4)
    m_raw = StickSlipMonitor(window=4)
    for v in [12, 228, 12, 228]:
        m.update(v, surface_rpm=120)
        m_raw.update(v)
    assert m.ssi == pytest.approx(m_raw.ssi) == pytest.approx(0.9)


# ---------- geopressure window ----------
@pytest.fixture(scope="module")
def well():
    return WellModel.from_yaml()


def test_ecd_inside_window_is_ok(well):
    m = GeopressureMonitor(well, persist_s=0)
    assert m.update(1300, 1254) is None                  # layer 1: pore 1000, frac 1447.5


def test_ecd_below_pore_pressure_is_kick_risk(well):
    m = GeopressureMonitor(well, persist_s=2)
    assert m.update(2450, 1254) is None                  # Pozo D-129: pore 1274 kg/m³, needs MPD
    assert m.update(2450, 1254) == "KICK_RISK"


def test_ecd_above_shoe_limit_is_fracture_risk(well):
    m = GeopressureMonitor(well, persist_s=0)
    assert m.update(2450, 1460) == "FRACTURE_RISK"       # local Fg 1753 but shoe limit 1447.5


def test_geopressure_ignored_in_cased_hole(well):
    assert GeopressureMonitor(well, persist_s=0).update(1000, 900) is None
