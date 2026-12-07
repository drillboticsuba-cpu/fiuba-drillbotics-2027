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


def test_arranca_en_estado_seguro():
    c = FakeClock(); s = make(c)
    assert s.safe_state
    assert s.authorize({"wob_sp": 50, "rpm_sp": 120, "drill_enable": 1}) == {"wob_sp": 0, "rpm_sp": 0, "drill_enable": 0}


def test_recorta_a_los_limites():
    c = FakeClock(); s = make(c); s.reset("test")
    s.limits["wob_sp"].max_rate = None
    out = s.authorize({"wob_sp": 500})
    assert out["wob_sp"] == 100
    assert any(e.kind == "RECORTE" for e in s.events)


def test_limita_la_tasa_de_cambio():
    c = FakeClock(); s = make(c); s.reset("test")
    out1 = s.authorize({"rpm_sp": 120})          # parte de 0: primer ciclo dt=1 s
    assert out1["rpm_sp"] == pytest.approx(10)
    c.t += 1
    out2 = s.authorize({"rpm_sp": 120})
    assert out2["rpm_sp"] == pytest.approx(20)


def test_rechaza_setpoints_sin_limite():
    c = FakeClock(); s = make(c); s.reset("test")
    assert "flow_sp" not in s.authorize({"flow_sp": 2000})


def test_watchdog_lleva_a_estado_seguro():
    c = FakeClock(); s = make(c); s.reset("test")
    s.heartbeat()
    c.t += 10                                    # el lazo dejó de latir
    out = s.authorize({"wob_sp": 50})
    assert s.safe_state and "watchdog" in s.safe_reason
    assert out["wob_sp"] == 0


def test_estado_seguro_queda_enclavado_hasta_reset():
    c = FakeClock(); s = make(c); s.reset("test")
    s.trip("kick")
    for _ in range(5):
        c.t += 1; s.heartbeat()
        assert s.authorize({"wob_sp": 50})["wob_sp"] == 0
    s.reset("operador")
    assert not s.safe_state
