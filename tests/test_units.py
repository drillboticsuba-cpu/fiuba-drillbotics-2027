import pytest

from data import units as u


def test_caudal_ida_y_vuelta():
    assert u.lpm_to_m3s(1800) == pytest.approx(0.03)
    assert u.m3s_to_lpm(u.lpm_to_m3s(2400)) == pytest.approx(2400)


def test_rpm_como_en_el_tutorial_de_openlab():
    assert u.rpm_to_revs(120) == pytest.approx(2.0)      # 120 rev/min -> 2 rev/s
    assert u.revs_to_rpm(u.rpm_to_revs(135)) == pytest.approx(135)


def test_fuerza_torque_presion_rop():
    assert u.kn_to_n(25) == 25_000
    assert u.nm_to_knm(18_400) == pytest.approx(18.4)
    assert u.pa_to_mpa(21.7e6) == pytest.approx(21.7)
    assert u.ms_to_mh(u.mh_to_ms(18)) == pytest.approx(18)


@pytest.mark.parametrize("a,b", [("kN.m", "kN·m"), ("rev/min", "rpm"), ("L/min", "lpm"), ("m3/s", "m³/s")])
def test_alias_de_unidades(a, b):
    assert u.same_unit(a, b)


def test_unidades_distintas():
    assert not u.same_unit("kN", "N")
    assert not u.same_unit(None, "m")
