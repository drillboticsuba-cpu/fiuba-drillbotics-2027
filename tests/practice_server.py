"""Practice OPC UA server that mimics the Drillbotics one.

Used to develop and test without the official image. Signal names are
ILLUSTRATIVE: the real ones will be confirmed with the official server.

Run:      python -m tests.practice_server
Endpoint: opc.tcp://127.0.0.1:4840/drillbotics/

It has toy physics (not a real model): torque rises with WOB and RPM, flow out
follows flow in with a delay (as when pumps start), depth advances if drilling
is enabled and there is weight on bit, bit RPM oscillates (stick-slip) with high
WOB and low RPM, and ECD rises with flow (~1254 kg/m³ at 1800 L/min, report §6.5).
The bit starts just below the casing shoe (1200 m), at the top of the open hole.
"""
from __future__ import annotations

import asyncio
import math
import random

from asyncua import Server

# name: (unit, initial value, writable)
SIGNALS = {
    "RotationalSpeedSetPoint": ("rev/min", 0.0, True),
    "WOBSetPoint": ("kN", 0.0, True),
    "FlowRateSetPoint": ("L/min", 0.0, True),
    "DrillingEnable": ("bool", False, True),
    "SurfaceTorque": ("kN.m", 0.0, False),
    "StandpipePressure": ("MPa", 0.0, False),
    "FlowRateIn": ("L/min", 0.0, False),
    "FlowRateOut": ("L/min", 0.0, False),
    "BitDepth": ("m", 1250.0, False),
    "HoleDepth": ("m", 1250.0, False),
    "Hookload": ("kN", 900.0, False),
    "ROPSurface": ("m/h", 0.0, False),
    "BitRotationalSpeed": ("rev/min", 0.0, False),
    "ECD": ("kg/m3", 1180.0, False),
}


async def serve(url: str = "opc.tcp://127.0.0.1:4840/drillbotics/",
                stop: asyncio.Event | None = None,
                drop: set[str] | None = None,
                ready: asyncio.Event | None = None,
                dt: float = 0.2) -> None:
    """Start the server. `drop` removes signals (to test 'missing signal')."""
    drop = drop or set()
    server = Server()
    await server.init()
    server.set_endpoint(url)
    server.set_server_name("Drillbotics UBA practice server")
    idx = await server.register_namespace("urn:uba:drillbotics:practice")
    rig = await server.nodes.objects.add_object(idx, "Rig")
    n = {}
    for name, (unit, value, writable) in SIGNALS.items():
        if name in drop:
            continue
        var = await rig.add_variable(idx, name, value)
        await var.add_property(idx, "Unit", unit)
        if writable:
            await var.set_writable()
        n[name] = var

    async def val(name, default=0.0):
        return await n[name].read_value() if name in n else default

    async def put(name, value):
        if name in n:
            await n[name].write_value(value)

    async with server:
        if ready:
            ready.set()
        t, q_in, q_out = 0.0, 0.0, 0.0
        while not (stop and stop.is_set()):
            rpm = await val("RotationalSpeedSetPoint")
            wob = await val("WOBSetPoint")
            q_sp = await val("FlowRateSetPoint")
            on = bool(await val("DrillingEnable", False))
            q_in += (q_sp - q_in) * min(1.0, dt / 2.0)         # pumps: ~2 s
            q_out += (q_in - q_out) * min(1.0, dt / 15.0)      # return: ~15 s delay
            drilling = on and wob > 0 and rpm > 0
            rop = 0.25 * wob * math.sqrt(max(rpm, 0)) / 10 if drilling else 0.0   # m/h, toy
            depth = await val("BitDepth", 1250.0) + rop / 3600 * dt
            stick = wob > 60 and rpm < 100                          # high weight and low rotation -> stick-slip
            osc = 2.0 if stick else 0.3
            torque = (0.12 * wob + 0.02 * rpm + osc * math.sin(t * 1.3)) if drilling else 0.01 * rpm
            bit_rpm = rpm * (1 + (1.0 if stick else 0.1) * math.sin(t * 1.3)) if drilling else rpm
            await put("FlowRateIn", q_in)
            await put("FlowRateOut", q_out)
            await put("SurfaceTorque", max(0.0, torque))
            await put("StandpipePressure", 2e-6 * q_in ** 2 + random.uniform(-0.05, 0.05))
            await put("ROPSurface", rop)
            await put("BitDepth", depth)
            await put("HoleDepth", max(depth, await val("HoleDepth", depth)))
            await put("Hookload", 900.0 - (wob if drilling else 0.0))
            await put("BitRotationalSpeed", max(0.0, bit_rpm))
            await put("ECD", 1180.0 + 2.284e-5 * q_in ** 2)
            t += dt
            await asyncio.sleep(dt)


if __name__ == "__main__":
    print("Practice server at opc.tcp://127.0.0.1:4840/drillbotics/  (Ctrl+C to exit)")
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
