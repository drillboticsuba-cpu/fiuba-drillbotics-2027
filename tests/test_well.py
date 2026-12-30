"""The well model reproduces the numbers of the test-parameters PDF (Team A) and the
Phase I report, Ch. 6 / App. B.3.5. If one of these fails, a parameter in
config/well_gsj.yaml or a formula in models/well.py drifted from the documents."""
import pytest

from models.well import WellModel


@pytest.fixture(scope="module")
def well():
    return WellModel.from_yaml()


def test_temperatures_at_shoe_and_td(well):              # PDF §1
    assert well.temperature_c(1200) == pytest.approx(55.6, abs=0.05)
    assert well.temperature_c(2600) == pytest.approx(105.3, abs=0.05)


def test_layer_lookup(well):
    assert well.layer_at(1100) is None                    # cased hole, above the shoe
    assert well.layer_at(1200).id == 1
    assert well.layer_at(1550).id == 2                    # a boundary belongs to the deeper layer
    assert well.layer_at(2450).name == "Pozo D-129 (Top)"
    assert well.layer_at(2600).id == 4
    assert well.layer_at(2700) is None


@pytest.mark.parametrize("layer_id,ccs", [(1, 41.0), (2, 64.9), (3, 95.7), (4, 63.7)])
def test_ccs_at_layer_mid_depth(well, layer_id, ccs):     # PDF §2, report Table 6.1
    layer = well.layers[layer_id - 1]
    assert well.ccs_mpa(layer.mid_m) == pytest.approx(ccs, abs=0.05)


def test_buoyancy_factor(well):                           # PDF §3, report §6.2
    assert well.buoyancy_factor() == pytest.approx(0.850, abs=0.001)


def test_shoe_limits(well):                               # PDF §3, report B.3.5
    assert well.grad_to_density(14.20) == pytest.approx(1447.5, abs=0.05)
    assert well.maasp_static_mpa() == pytest.approx(3.15, abs=0.005)
    assert well.maasp_limit_mpa() == pytest.approx(2.86, abs=0.005)


def test_fracture_limit_is_the_weaker_of_layer_and_shoe(well):
    assert well.fracture_limit_eq_density(1300) == pytest.approx(1447.5, abs=0.05)   # layer 1 = shoe
    assert well.fracture_limit_eq_density(2450) == pytest.approx(1447.5, abs=0.05)   # shoe governs


def test_reference_trajectory_md(well):                   # report B.3.1
    assert well.md_at_tvd(1200) == 1200
    assert well.md_at_tvd(2600) == pytest.approx(2785.8, abs=0.1)


def test_minimum_hole_cleaning_flow(well):                # report §6.5-4, B.3.5
    assert well.annulus_area_m2() == pytest.approx(0.02394, abs=1e-5)
    assert well.min_flow_rate_calc_l_min() == pytest.approx(1041, abs=1)
    assert well.min_flow_rate_l_min() == pytest.approx(1198, abs=1)       # rounded to 1,200 in the report


def test_bingham_ecd_and_mpd_backpressure(well):          # report §6.5-4, B.3.5
    md = well.md_at_tvd(2600)
    assert well.annular_loss_mpa(1800, md) == pytest.approx(1.89, abs=0.005)
    ecd = well.ecd_kg_m3(1800, 2600, md)
    assert ecd == pytest.approx(1254, abs=0.5)
    assert well.mpd_backpressure_mpa(1330, ecd, 2600) == pytest.approx(1.94, abs=0.005)


@pytest.mark.parametrize("md", [800.0, 1200.0, 1250.0, 1400.0, 1515.6, 2000.0, 2785.8])
def test_tvd_at_md_inverts_md_at_tvd(well, md):
    assert well.md_at_tvd(well.tvd_at_md(md)) == pytest.approx(md, abs=1e-6)


def test_layer_boundary_is_by_tvd(well):
    md_top2 = well.md_at_tvd(1550)                   # build section: MD > TVD
    assert md_top2 == pytest.approx(1573.35, abs=0.01)
    assert well.layer_at(well.tvd_at_md(md_top2 - 0.1)).id == 1
    assert well.layer_at(well.tvd_at_md(md_top2 + 0.1)).id == 2


def test_standpipe_pressure_components(well):
    # Nominal 1800 L/min at 1250 m MD: turbulent pipe flow, assumed TFA 3.80e-4 m².
    assert well.drillpipe_loss_mpa(1800, 1250) == pytest.approx(1.83, abs=0.02)
    assert well.bit_pressure_drop_mpa(1800) == pytest.approx(4.07, abs=0.02)
    assert well.standpipe_pressure_mpa(1800, 1250) == pytest.approx(6.75, abs=0.03)
    assert well.standpipe_pressure_mpa(2400, well.md_at_tvd(2600)) < 28.0      # under the SPP trip at max flow, TD
    assert well.standpipe_pressure_mpa(0, 1250) == 0.0


@pytest.mark.parametrize("md", [1000.0, 1250.0, 1500.0, 2785.8])
def test_vertical_section_integrates_inclination(well, md):
    import math
    step, vs, tvd, s = 0.05, 0.0, 0.0, 0.0
    while s < md - 1e-9:                       # midpoint rule over the reference inclination
        inc = math.radians(well.inclination_deg_at_md(s + step / 2))
        vs, tvd, s = vs + step * math.sin(inc), tvd + step * math.cos(inc), s + step
    assert well.vertical_section_at_md(md) == pytest.approx(vs, abs=0.05)
    assert well.tvd_at_md(md) == pytest.approx(tvd, abs=0.05)
    assert well.total_depth_md() == pytest.approx(2785.8, abs=0.1)
