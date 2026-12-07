from safety.alarms import FlowBalanceMonitor, TorqueOscillationMonitor


def test_no_hay_falsa_alarma_al_arrancar_bombas():
    """El caso del primer prototipo: salida 1642 vs entrada 1800 L/min al arrancar."""
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=60, persist_s=5)
    for _ in range(30):
        assert m.update(1800, 1642) is None


def test_detecta_kick_persistente_despues_de_estabilizar():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=10, persist_s=5)
    for _ in range(12):
        assert m.update(1800, 1800) is None
    res = [m.update(1800, 2100) for _ in range(6)]
    assert res[:4] == [None] * 4          # todavía no persistió 5 s
    assert "KICK" in res


def test_detecta_perdida():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=0, persist_s=3)
    m.update(1800, 1800)
    assert [m.update(1800, 1500) for _ in range(3)][-1] == "PERDIDA"


def test_un_pico_aislado_no_alarma():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=0, persist_s=3)
    m.update(1800, 1800)
    assert m.update(1800, 2200) is None
    assert m.update(1800, 1800) is None


def test_cambio_de_caudal_reinicia_la_estabilizacion():
    m = FlowBalanceMonitor(threshold_lpm=150, warmup_s=10, persist_s=2)
    for _ in range(12):
        m.update(1800, 1800)
    for _ in range(5):
        assert m.update(2400, 1900) is None   # subieron las bombas: hay que esperar


def test_oscilacion_de_torque():
    m = TorqueOscillationMonitor(window_s=5, threshold_knm=1.5)
    assert not any(m.update(v) for v in [8.0, 8.2, 8.1, 8.3, 8.1])
    assert any(m.update(v) for v in [10.5, 6.2, 10.6, 6.3, 10.4])
