"""Integration tests against the practice server (real OPC UA, in memory)."""
import asyncio
import csv
import socket

import pytest

from interface.client import PlantInterface
from interface.discovery import MissingSignals
from main import load_config, run
from models.well import WellModel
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
    well = WellModel.from_yaml()                                      # CCS at the bit TVD with the logged ECD
    tvd = well.tvd_at_md(float(rows[-1]["bit_depth_m"]))
    assert float(rows[-1]["ccs_MPa"]) == pytest.approx(well.ccs_mpa(tvd, float(rows[-1]["ecd_kgm3"])), rel=1e-6)
    assert 40.0 < float(rows[-1]["ccs_MPa"]) < 43.0                   # layer 1, circulating
    assert float(rows[-1]["ssi"]) < 0.8                               # no stick-slip at nominal point
    assert not any(e.kind == "TRIP" for e in sup.events)
    # 1.5 s is shorter than the 5 s circulation interlock: the loop stays in the approach,
    # with drilling held by the supervisor (the full sequence is in tests/test_modes.py).
    assert {r["mode"] for r in rows} == {"OFF_BOTTOM"}
    assert all(float(r["wob_sp_kN"]) == 0.0 for r in rows)


def test_direct_read_mode_works(tmp_path):
    out = tmp_path / "run.csv"

    async def t(url):
        cfg = cfg_for(url)
        cfg["loop_period_s"], cfg["subscription_hz"] = 0.1, 0
        return await run(cfg, seconds=1.0, csv_path=str(out))
    sup = with_server(t)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert len(rows) >= 8 and all(r["read_ms"] for r in rows)
    assert not any(e.kind == "TRIP" for e in sup.events)


def test_subscription_feeds_link_columns(tmp_path):
    out = tmp_path / "run.csv"

    async def t(url):
        cfg = cfg_for(url)
        cfg["loop_period_s"] = 0.2
        return await run(cfg, seconds=1.6, csv_path=str(out))
    with_server(t)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert all(float(r["rtt_ms"]) < 250 for r in rows)
    assert all(float(r["link_age_s"]) < 1.0 for r in rows)
    assert all(r["alarm_level"] in ("", "INFO") for r in rows)


def fast_link(cfg):
    cfg["loop_period_s"] = 0.2
    cfg["link"] = {**cfg["link"], "timeout_s": 1.0, "reconnect_s": 0.3, "probe_timeout_s": 0.5}
    return cfg


async def wait_rows(path, n, timeout=15):
    """Wait until the run CSV has n data rows (the loop is really running)."""
    for _ in range(int(timeout / 0.05)):
        if path.exists() and sum(1 for _ in open(path, encoding="utf-8")) > n:
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(f"{path} never reached {n} rows")


async def start_server(url):
    stop, ready = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(serve(url, stop=stop, ready=ready, dt=0.05))
    await asyncio.wait_for(ready.wait(), 10)
    return stop, task


def test_server_dies_trips_and_run_ends_normally(tmp_path):
    out = tmp_path / "run.csv"

    async def scenario():
        url = f"opc.tcp://127.0.0.1:{free_port()}/drillbotics/"
        stop, task = await start_server(url)
        runner = asyncio.create_task(run(fast_link(cfg_for(url)), seconds=4, csv_path=str(out)))
        await wait_rows(out, 3)
        stop.set()
        await asyncio.wait_for(task, 10)
        return await asyncio.wait_for(runner, 30)
    sup = asyncio.run(scenario())
    assert any(e.kind == "TRIP" and "link" in e.detail for e in sup.events)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert len(rows) >= 18                                   # keeps logging while the link is down
    lost = [r for r in rows if "LINK_LOST" in r["event"]]
    assert lost and all(r["state"] == "SAFE" and r["alarm_level"] == "CRITICAL" for r in lost)
    assert rows[-1]["state"] == "SAFE"


def test_reconnects_and_stays_latched_safe(tmp_path):
    out = tmp_path / "run.csv"

    async def scenario():
        url = f"opc.tcp://127.0.0.1:{free_port()}/drillbotics/"
        stop, task = await start_server(url)
        cfg = fast_link(cfg_for(url))
        # long enough for the practice server to stop and start again (slow on asyncua 1.x)
        runner = asyncio.create_task(run(cfg, seconds=14, csv_path=str(out)))
        await wait_rows(out, 3)
        stop.set()
        await asyncio.wait_for(task, 10)
        await asyncio.sleep(0.5)
        stop, task = await start_server(url)                 # same endpoint comes back
        try:
            sup = await asyncio.wait_for(runner, 30)
            async with PlantInterface(cfg) as plant:
                enable = await plant.nodes["drill_enable"].read_value()
                flow = await plant.nodes["flow_sp"].read_value()
            return sup, enable, flow
        finally:
            stop.set()
            await asyncio.wait_for(task, 10)
    sup, enable, flow = asyncio.run(scenario())
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    restored = [i for i, r in enumerate(rows) if "LINK_RESTORED" in r["event"]]
    assert restored, "never reconnected"
    after = rows[restored[0]:]
    assert all(r["state"] == "SAFE" for r in after)           # latched: only the operator releases it
    assert after[-1]["bit_depth_m"]                           # measurements flow again
    assert enable is False and flow == 1500.0                 # safe state rewritten on the new server
    assert [e.kind for e in sup.events].count("RESET") == 1   # no automatic reset


def test_latency_tool_goes_through_supervisor_and_ends_safe():
    from interface.latency import DEFAULT_STEPS, measure

    async def t(url):
        cfg = cfg_for(url)
        res = await measure(cfg, DEFAULT_STEPS + ["rpm_sp:bit_rpm:500"], probes=10)
        async with PlantInterface(cfg) as plant:
            return res, await plant.nodes["rpm_sp"].read_value(), await plant.nodes["drill_enable"].read_value()
    res, rpm, enable = with_server(t)
    assert res["probe"]["samples"] == 10 and res["probe"]["p95_ms"] < 250
    rpm_step, flow_step, big = res["steps"]
    assert 0 < rpm_step["dead_time_s"] < 1.0 and flow_step["dead_time_s"] < 2.0
    assert big["sent_delta"] == 10.0                     # 500 rev/min asked, rate limit lets 10 through
    assert rpm == 0.0 and enable is False                # safe state written at the end
