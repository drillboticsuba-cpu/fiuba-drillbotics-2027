"""The safety limits in config/config.yaml must match the engineering calculations
of the Phase I report (§6.5), recomputed from config/well_gsj.yaml.

If someone edits a limit by hand, or a parameter of the well changes, this test
says which number no longer agrees with the documents (see docs/limits.md)."""
import pytest

from main import load_config
from models import mechanics as m
from models.well import WellModel


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.fixture(scope="module")
def well(cfg):
    return WellModel.from_yaml(cfg["well_model"])


def test_wob_limit_is_the_buckling_limit(cfg, well):
    assert cfg["limits"]["wob_sp"]["max"] == pytest.approx(m.wob_limit_kn(well), abs=0.05)
    assert cfg["limits"]["wob_sp"]["max"] <= well.p["rig"]["wob_actuator_max_kn"]


def test_rpm_limit_within_top_drive(cfg, well):
    assert cfg["limits"]["rpm_sp"]["max"] <= well.p["rig"]["top_drive"]["max_rpm"]


def test_flow_limits_match_pumps(cfg, well):
    pumps = well.p["rig"]["pumps"]
    assert cfg["limits"]["flow_sp"]["max"] == pumps["flow_max_l_min"]
    assert cfg["limits"]["flow_sp"]["max_rate"] == pumps["flow_ramp_l_min_per_s"]


def test_torque_limit_is_the_top_drive_soft_cap(cfg, well):
    td = m.TopDriveEnvelope.from_well(well)
    soft = well.p["design"]["safety_factor"]["top_drive_soft_cap"]
    torque = cfg["measurement_limits"]["torque"]
    assert torque["max"] == pytest.approx(soft * td.max_torque_kn_m, abs=0.05)
    assert torque["max_power_kw"] == pytest.approx(soft * td.power_kw, abs=0.05)
    assert torque["max"] < m.twist_off_limit_kn_m(well)          # the rig, not the pipe, governs


def test_spp_limit_below_pump_rating(cfg, well):
    assert cfg["measurement_limits"]["spp"]["max"] <= well.p["rig"]["pumps"]["spp_max_mpa"]


def test_low_flow_alarm_is_q_min(cfg, well):
    q_min = cfg["measurement_limits"]["flow_in"]["min"]
    assert q_min == pytest.approx(well.min_flow_rate_l_min(), abs=5)     # 1198 -> 1200 in the report


def test_safe_state_keeps_hole_cleaning_flow(cfg):
    assert cfg["safe_state"]["flow_sp"] >= cfg["measurement_limits"]["flow_in"]["min"]
    assert cfg["safe_state"]["drill_enable"] == 0 and cfg["safe_state"]["wob_sp"] == 0


def test_example_controller_targets_are_within_limits(cfg):
    from control.example import SimpleController
    c = SimpleController()
    assert c.wob_target_kN <= cfg["limits"]["wob_sp"]["max"]
    assert c.rpm_max <= cfg["limits"]["rpm_sp"]["max"]
    assert c.flow_Lmin <= cfg["limits"]["flow_sp"]["max"]


def test_drilling_interlock_is_q_min(cfg, well):
    assert cfg["interlocks"]["drilling"]["flow_in_min"] == pytest.approx(well.min_flow_rate_l_min(), abs=5)
