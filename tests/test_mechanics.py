"""The mechanics model reproduces the Phase I report §6.4 (Table 6.4), §6.5 and
App. B.2/B.3 (Table 6.5)."""
import pytest

from models import mechanics as m
from models.well import WellModel


@pytest.fixture(scope="module")
def well():
    return WellModel.from_yaml()


def test_drill_pipe_properties(well):                     # report Table B.2
    dp = m.drill_pipe(well)
    assert dp.area_m2 * 1e4 == pytest.approx(34.05, abs=0.01)
    assert dp.inertia_m4 == pytest.approx(5.942e-6, rel=1e-3)
    assert m.buoyed_weight_n_m(well) == pytest.approx(258.4, abs=0.05)
    premium = m.drill_pipe_premium(well)
    assert premium.od_m * 1000 == pytest.approx(123.32, abs=0.01)
    assert premium.area_m2 * 1e4 == pytest.approx(26.81, abs=0.01)
    assert premium.polar_m4 == pytest.approx(9.050e-6, rel=1e-3)


def test_buckling_and_wob_limit(well):                    # report §6.5-1
    assert m.sinusoidal_buckling_kn(well) == pytest.approx(119.5, abs=0.05)
    assert m.helical_buckling_kn(well) == pytest.approx(169.0, abs=0.05)
    assert m.wob_limit_kn(well) == pytest.approx(95.6, abs=0.05)


def test_twist_off_limit(well):                           # report §6.5-2
    assert m.von_mises_torque_kn_m(well) == pytest.approx(73.7, abs=0.05)
    assert m.twist_off_limit_kn_m(well) == pytest.approx(61.4, abs=0.05)


def test_dls_limit(well):                                 # report §6.5-4, B.3.6
    assert m.dls_fatigue_calc_deg_30m(well) == pytest.approx(5.50, abs=0.005)
    assert m.dls_limit_deg_30m(well) == pytest.approx(5.00, abs=0.005)


def test_top_drive_envelope(well):                        # report §6.2, Fig. 6.2b
    td = m.TopDriveEnvelope.from_well(well)
    assert td.power_kw == pytest.approx(502.65, abs=0.01)
    assert td.max_torque_at(60) == 40.0
    assert td.max_torque_at(120) == pytest.approx(40.0)
    assert td.max_torque_at(200) == pytest.approx(24.0)
    soft = well.p["design"]["safety_factor"]["top_drive_soft_cap"]
    assert soft * td.max_torque_at(120) == pytest.approx(36.0)        # rig soft cap, §6.5-2
    assert soft * td.max_torque_at(200) == pytest.approx(21.6)


def test_bit_area():                                      # report §6.4
    assert m.bit_area_m2(0.2159) == pytest.approx(0.03661, abs=1e-5)


# report Table 6.4: WOB 80 kN, 120 rev/min, F_side 10 kN
@pytest.mark.parametrize("layer_id,mu,tob,rop,lateral,mse", [
    (1, 0.75, 4.32, 46.4, 1.45, 117.1),
    (2, 0.65, 3.74, 25.2, 0.79, 185.4),
    (3, 0.50, 2.88, 13.1, 0.41, 273.4),
    (4, 0.60, 3.45, 23.7, 0.74, 182.0),
])
def test_bit_model_table_6_4(well, layer_id, mu, tob, rop, lateral, mse):
    r = m.bit_response(well, well.layers[layer_id - 1].mid_m, wob_kn=80, rpm=120, side_force_kn=10)
    assert r.mu == pytest.approx(mu)
    assert r.tob_kn_m == pytest.approx(tob, abs=0.005)
    assert r.rop_axial_m_h == pytest.approx(rop, abs=0.05)
    assert r.rop_lateral_m_h == pytest.approx(lateral, abs=0.005)
    assert r.target_mse_mpa == pytest.approx(mse, abs=0.15)          # report rounds CCS first


def test_mse_equals_ccs_over_eta_at_model_rop(well):
    """Teale MSE closes the loop with the bit model: at the model's ROP, MSE = CCS / η."""
    r = m.bit_response(well, 1375, wob_kn=80, rpm=120)
    mse = m.mse_mpa(80, 120, r.tob_kn_m, m.bit_area_m2(well.hole_d), r.rop_axial_m_h)
    assert mse == pytest.approx(r.target_mse_mpa, rel=1e-9)


def test_off_bottom_torque_grows_with_inclination():
    from models.mechanics import off_bottom_torque_kn_m
    well = WellModel.from_yaml()
    assert off_bottom_torque_kn_m(well, 1200) == 0.0                         # vertical to KOP
    t_kop, t_td = off_bottom_torque_kn_m(well, 1573.35), off_bottom_torque_kn_m(well, 2785.8)
    assert 0.3 < t_kop < t_td < 4.0                                          # well under the 36 kN·m soft cap
