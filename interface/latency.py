"""Latency measurement against an OPC UA server (guidelines §7.2: document loop period and latencies).

Two measurements, saved to a JSON file for the report:

  1. Link round trip: N reads of the server clock (Server_ServerStatus_CurrentTime)
     -> mean / p95 / max in ms.
  2. Step response: a small set-point step, AUTHORIZED BY THE SUPERVISOR like any
     other command, and the time until the measurement responds (dead time). It
     runs with drilling disabled and ends by writing the safe state.

Run (practice server in another terminal):
    python -m interface.latency                                   # rpm_sp -> bit_rpm, flow_sp -> flow_in
    python -m interface.latency --step rpm_sp:bit_rpm:5 --out runs/latency.json

With the official server, run it before the competition and copy the numbers
into the report. In competition it needs the operator's go-ahead: it moves set-points.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from interface.client import PlantInterface
from safety.supervisor import SafetySupervisor

DEFAULT_STEPS = ["rpm_sp:bit_rpm:5", "flow_sp:flow_in:100"]


async def probe_stats(plant: PlantInterface, n: int = 50, interval_s: float = 0.02) -> dict:
    rtts = []
    for _ in range(n):
        rtt = await plant.probe()
        if rtt is not None:
            rtts.append(rtt)
        await asyncio.sleep(interval_s)
    if not rtts:
        return {"samples": 0, "lost": n}
    rtts.sort()
    return {
        "samples": len(rtts), "lost": n - len(rtts),
        "mean_ms": round(statistics.fmean(rtts), 3),
        "p95_ms": round(rtts[min(len(rtts) - 1, int(0.95 * len(rtts)))], 3),
        "max_ms": round(rtts[-1], 3),
    }


async def step_response(plant: PlantInterface, sup: SafetySupervisor, role_sp: str, role_meas: str,
                        delta: float, timeout_s: float = 10.0, poll_s: float = 0.01) -> dict:
    """Step `role_sp` by `delta` from the safe state and time the response of `role_meas`."""
    meas = plant.nodes[role_meas]
    safe = dict(sup.safe_setpoints)
    try:
        sup.heartbeat()
        await plant.write(sup.authorize(safe))              # settle at the safe state first
        await asyncio.sleep(1.0)
        before = float(await meas.read_value())
        sup.reset("latency test (operator)")
        sup.heartbeat()                                      # this tool is the "loop" now
        proposed = {**safe, "drill_enable": 0, role_sp: safe.get(role_sp, 0.0) + delta}
        sent = sup.authorize(proposed)                       # supervisor: limits and rate of change
        threshold = 0.1 * abs(sent[role_sp] - safe.get(role_sp, 0.0))
        t0 = time.perf_counter()
        await plant.write(sent)
        write_ms = (time.perf_counter() - t0) * 1000.0
        dead_time = None
        while time.perf_counter() - t0 < timeout_s:
            if abs(float(await meas.read_value()) - before) > max(threshold, 1e-6):
                dead_time = time.perf_counter() - t0
                break
            await asyncio.sleep(poll_s)
        return {
            "setpoint": role_sp, "measurement": role_meas,
            "requested_delta": delta, "sent_delta": round(sent[role_sp] - safe.get(role_sp, 0.0), 6),
            "write_ms": round(write_ms, 3),
            "dead_time_s": None if dead_time is None else round(dead_time, 3),
            "timeout_s": timeout_s,
        }
    finally:
        sup.trip("latency test finished")
        await plant.write(sup.authorize({}))                 # safe state again


async def measure(cfg: dict, steps: list[str], probes: int = 50) -> dict:
    sup = SafetySupervisor.from_config(cfg)
    async with PlantInterface(cfg) as plant:
        result = {"endpoint": cfg["endpoint"], "probe": await probe_stats(plant, probes), "steps": []}
        for spec in steps:
            role_sp, role_meas, delta = spec.split(":")
            if role_sp not in plant.nodes or role_meas not in plant.nodes:
                result["steps"].append({"setpoint": role_sp, "measurement": role_meas, "skipped": "signal not found"})
                continue
            result["steps"].append(await step_response(plant, sup, role_sp, role_meas, float(delta)))
    return result


def main(argv: list[str] | None = None) -> dict:
    from main import load_config

    ap = argparse.ArgumentParser(description="Measure OPC UA link and step-response latencies")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--step", action="append", help="setpoint:measurement:delta (repeatable)")
    ap.add_argument("--probes", type=int, default=50)
    ap.add_argument("--out", default="runs/latency.json")
    args = ap.parse_args(argv)
    result = asyncio.run(measure(load_config(args.config), args.step or DEFAULT_STEPS, args.probes))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    main()
