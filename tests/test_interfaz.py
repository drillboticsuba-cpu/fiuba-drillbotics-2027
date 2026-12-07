"""Pruebas de integración contra el servidor de práctica (OPC UA real, en memoria)."""
import asyncio
import csv
import socket

import pytest

from interface.client import PlantInterface
from interface.discovery import MissingSignals
from main import load_config, run
from tests.servidor_practica import serve


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def with_server(coro_fn, drop=None):
    """Levanta el servidor de práctica en un puerto libre, corre la prueba y lo apaga."""
    async def scenario():
        url = f"opc.tcp://127.0.0.1:{free_port()}/drillbotics/"
        stop, ready = asyncio.Event(), asyncio.Event()
        task = asyncio.create_task(serve(url, stop=stop, drop=drop, ready=ready, dt=0.05))
        await asyncio.wait_for(ready.wait(), 10)
        try:
            return await coro_fn(url)
        finally:
            stop.set()
            await asyncio.wait_for(task, 10)
    return asyncio.run(scenario())


def cfg_for(url):
    cfg = load_config()
    cfg["endpoint"] = url
    return cfg


def test_descubre_todas_las_senales():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return set(plant.nodes)
    roles = with_server(t)
    assert {"rpm_sp", "wob_sp", "flow_sp", "drill_enable", "torque", "spp",
            "flow_in", "flow_out", "bit_depth", "hookload", "hole_depth", "rop"} <= roles


def test_no_confunde_medicion_con_setpoint():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return {r: (await n.read_browse_name()).Name for r, n in plant.nodes.items()}
    names = with_server(t)
    assert names["flow_in"] == "FlowRateIn" and names["flow_sp"] == "FlowRateSetPoint"


def test_si_falta_una_senal_obligatoria_no_arranca():
    async def t(url):
        async with PlantInterface(cfg_for(url)):
            pass
    with pytest.raises(MissingSignals, match="torque"):
        with_server(t, drop={"SurfaceTorque"})


def test_si_falta_una_opcional_avisa_y_arranca():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return plant.notes
    notes = with_server(t, drop={"ROPSurface"})
    assert any("rop" in n for n in notes)


def test_escribe_y_lee_setpoints():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            await plant.write({"rpm_sp": 120, "drill_enable": 1})
            return await plant.nodes["rpm_sp"].read_value(), await plant.nodes["drill_enable"].read_value()
    assert with_server(t) == (120.0, True)


def test_lazo_completo_genera_csv_y_termina_seguro(tmp_path):
    out = tmp_path / "corrida.csv"

    async def t(url):
        cfg = cfg_for(url)
        cfg["periodo_lazo_s"] = 0.1
        sup = await run(cfg, seconds=1.5, csv_path=str(out))
        async with PlantInterface(cfg) as plant:            # tras el lazo: estado seguro escrito
            return sup, await plant.nodes["drill_enable"].read_value()
    sup, enable = with_server(t)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert len(rows) >= 10
    assert rows[-1]["time_utc"].endswith("Z")
    assert enable is False
