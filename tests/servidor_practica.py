"""Servidor OPC UA de práctica que imita al de Drillbotics.

Sirve para desarrollar y probar sin la imagen oficial. Los nombres de las
señales son ILUSTRATIVOS: los reales se confirman con el servidor oficial.

Correr:   python -m tests.servidor_practica
Endpoint: opc.tcp://127.0.0.1:4840/drillbotics/

Tiene una física de juguete (no es un modelo real): el torque sube con WOB y RPM,
el caudal de salida sigue al de entrada con retraso (como al arrancar bombas) y
la profundidad avanza si la perforación está habilitada y hay peso.
"""
from __future__ import annotations

import asyncio
import math
import random

from asyncua import Server

# nombre: (unidad, valor inicial, escribible)
SIGNALS = {
    "RotationalSpeedSetPoint": ("rev/min", 0.0, True),
    "WOBSetPoint": ("kN", 0.0, True),
    "FlowRateSetPoint": ("L/min", 0.0, True),
    "DrillingEnable": ("bool", False, True),
    "SurfaceTorque": ("kN.m", 0.0, False),
    "StandpipePressure": ("MPa", 0.0, False),
    "FlowRateIn": ("L/min", 0.0, False),
    "FlowRateOut": ("L/min", 0.0, False),
    "BitDepth": ("m", 2450.0, False),
    "HoleDepth": ("m", 2450.0, False),
    "Hookload": ("kN", 900.0, False),
    "ROPSurface": ("m/h", 0.0, False),
}


async def serve(url: str = "opc.tcp://127.0.0.1:4840/drillbotics/",
                stop: asyncio.Event | None = None,
                drop: set[str] | None = None,
                ready: asyncio.Event | None = None,
                dt: float = 0.2) -> None:
    """Levanta el servidor. `drop` saca señales (para probar 'señal faltante')."""
    drop = drop or set()
    server = Server()
    await server.init()
    server.set_endpoint(url)
    server.set_server_name("Servidor de practica Drillbotics UBA")
    idx = await server.register_namespace("urn:uba:drillbotics:practica")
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
            q_in += (q_sp - q_in) * min(1.0, dt / 2.0)         # bombas: ~2 s
            q_out += (q_in - q_out) * min(1.0, dt / 15.0)      # retorno: ~15 s de retraso
            drilling = on and wob > 0 and rpm > 0
            rop = 0.25 * wob * math.sqrt(max(rpm, 0)) / 10 if drilling else 0.0   # m/h, juguete
            depth = await val("BitDepth", 2450.0) + rop / 3600 * dt
            osc = 2.0 if (wob > 60 and rpm < 100) else 0.3          # mucho peso y poca rotación -> stick-slip
            torque = (0.12 * wob + 0.02 * rpm + osc * math.sin(t * 1.3)) if drilling else 0.01 * rpm
            await put("FlowRateIn", q_in)
            await put("FlowRateOut", q_out)
            await put("SurfaceTorque", max(0.0, torque))
            await put("StandpipePressure", 2e-6 * q_in ** 2 + random.uniform(-0.05, 0.05))
            await put("ROPSurface", rop)
            await put("BitDepth", depth)
            await put("HoleDepth", max(depth, await val("HoleDepth", depth)))
            await put("Hookload", 900.0 - (wob if drilling else 0.0))
            t += dt
            await asyncio.sleep(dt)


if __name__ == "__main__":
    print("Servidor de práctica en opc.tcp://127.0.0.1:4840/drillbotics/  (Ctrl+C para salir)")
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
