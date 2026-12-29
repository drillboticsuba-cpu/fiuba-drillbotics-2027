"""Integration tests against the practice server (real OPC UA, in memory)."""
import asyncio
import csv
import socket

import pytest

from interface.client import PlantInterface
from interface.discovery import MissingSignals
from main import load_config, run
from tests.practice_server import serve


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def with_server(coro_fn, drop=None):
    """Start the practice server on a free port, run the test and shut it down."""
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


def test_discovers_all_signals():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return set(plant.nodes)
    roles = with_server(t)
    assert {"rpm_sp", "wob_sp", "flow_sp", "drill_enable", "torque", "spp",
            "flow_in", "flow_out", "bit_depth", "hookload", "hole_depth", "rop",
            "bit_rpm", "ecd"} <= roles


def test_does_not_mistake_measurement_for_setpoint():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return {r: (await n.read_browse_name()).Name for r, n in plant.nodes.items()}
    names = with_server(t)
    assert names["flow_in"] == "FlowRateIn" and names["flow_sp"] == "FlowRateSetPoint"
    assert names["bit_rpm"] == "BitRotationalSpeed" and names["rpm_sp"] == "RotationalSpeedSetPoint"


def test_missing_required_signal_does_not_start():
    async def t(url):
        async with PlantInterface(cfg_for(url)):
            pass
    with pytest.raises(MissingSignals, match="torque"):
        with_server(t, drop={"SurfaceTorque"})


def test_missing_optional_signal_warns_and_starts():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            return plant.notes
    notes = with_server(t, drop={"ROPSurface"})
    assert any("rop" in n for n in notes)


def test_writes_and_reads_setpoints():
    async def t(url):
        async with PlantInterface(cfg_for(url)) as plant:
            await plant.write({"rpm_sp": 120, "drill_enable": 1})
            return await plant.nodes["rpm_sp"].read_value(), await plant.nodes["drill_enable"].read_value()
    assert with_server(t) == (120.0, True)


def test_full_loop_writes_csv_and_ends_safe(tmp_path):
    out = tmp_path / "run.csv"

    async def t(url):
        cfg = cfg_for(url)
        cfg["loop_period_s"] = 0.1
        sup = await run(cfg, seconds=1.5, csv_path=str(out))
        async with PlantInterface(cfg) as plant:            # after the loop: safe state written
            return sup, await plant.nodes["drill_enable"].read_value()
    sup, enable = with_server(t)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert len(rows) >= 10
    assert rows[-1]["time_utc"].endswith("Z")
    assert enable is False
    assert rows[-1]["layer"] == "1"                                   # bit starts below the shoe
    assert float(rows[-1]["ccs_MPa"]) == pytest.approx(41.0, abs=1.0)
    assert float(rows[-1]["ssi"]) < 0.8                               # no stick-slip at nominal point
    assert not any(e.kind == "TRIP" for e in sup.events)
