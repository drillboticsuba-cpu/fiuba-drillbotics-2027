"""Practice OPC UA server that mimics the Drillbotics one.

Used to develop and test without the official image. Signal names are
ILLUSTRATIVE: the real ones will be confirmed with the official server.

Run:      python -m tests.practice_server [--start-depth 1572.8] [--influx-at 120]
Endpoint: opc.tcp://127.0.0.1:4840/drillbotics/

The plant uses the Phase I report models with config/well_gsj.yaml, so the
numbers it produces are engineering numbers for the synthetic GSJ well:
  - ROP and torque on bit: Pessier & Fear / Teale bit model with the CCS and af of
    the layer at the bit (report §6.4, Table 6.4); depth advances along the
    reference build-and-hold trajectory (MD -> TVD, report B.3.1);
  - surface torque = torque on bit + soft-string rotating torque of the string;
  - SPP = drill-pipe + bit nozzles + annulus (Bingham / Fanning); ECD = mud
    density + annular loss (report §6.5);
  - hookload = buoyed string weight - WOB;
  - pumps reach the set-point with a ~2 s time constant and the return flow lags
    ~15 s behind (as when pumps start);
  - torsional stick-slip (bit RPM oscillating) with high WOB and low RPM;
  - optional influx (kick): extra return flow from `influx_at_s`.
Measurement noise is small and documented in the code. It is still not OpenLab:
no transient hydraulics, heat transfer or string dynamics.
"""
from __future__ import annotations

import argparse
import asyncio
import math
import random

from asyncua import Server

from models.mechanics import bit_response, buoyed_weight_n_m, off_bottom_torque_kn_m
from models.well import WellModel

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
                dt: float = 0.2,
                start_depth_m: float = 1250.0,
                influx_at_s: float | None = None,
                influx_l_min: float = 400.0) -> None:
    """Start the server. `drop` removes signals (to test 'missing signal')."""
    drop = drop or set()
    well = WellModel.from_yaml()
    w_buoyed = buoyed_weight_n_m(well) / 1000.0                    # kN/m
    server = Server()
    await server.init()
    server.set_endpoint(url)
    server.set_server_name("Drillbotics UBA practice server")
    idx = await server.register_namespace("urn:uba:drillbotics:practice")
    rig = await server.nodes.objects.add_object(idx, "Rig")
    n = {}
    initial = {"BitDepth": start_depth_m, "HoleDepth": start_depth_m, "Hookload": w_buoyed * start_depth_m,
               "ECD": well.mud_density}
    for name, (unit, value, writable) in SIGNALS.items():
        if name in drop:
            continue
        var = await rig.add_variable(idx, name, initial.get(name, value))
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
        t, q_in, q_out, md = 0.0, 0.0, 0.0, start_depth_m
        hole = start_depth_m
        while not (stop and stop.is_set()):
            rpm = await val("RotationalSpeedSetPoint")
            wob_sp = await val("WOBSetPoint")
            q_sp = await val("FlowRateSetPoint")
            on = bool(await val("DrillingEnable", False))
            q_in += (q_sp - q_in) * min(1.0, dt / 2.0)          # pumps: ~2 s
            influx = influx_l_min if influx_at_s is not None and t >= influx_at_s and q_in > 100 else 0.0
            q_out += (q_in + influx - q_out) * min(1.0, dt / 15.0)  # return: ~15 s delay
            tvd = well.tvd_at_md(md)
            drilling = on and wob_sp > 0 and rpm > 0 and well.layer_at(tvd) is not None
            wob = wob_sp if drilling else 0.0
            bit = bit_response(well, tvd, wob, rpm) if drilling else None
            rop = bit.rop_axial_m_h if bit else 0.0
            md += rop / 3600.0 * dt
            hole = max(hole, md)
            stick = drilling and wob > 60 and rpm < 100           # high weight and low rotation -> stick-slip
            torque = (bit.tob_kn_m if bit else 0.0) + (off_bottom_torque_kn_m(well, md) if rpm > 0 else 0.0)
            torque *= 1 + (0.35 if stick else 0.03) * math.sin(t * 1.3)   # torsional oscillation (+-3 % normal)
            bit_rpm = rpm * (1 + (1.0 if stick else 0.1) * math.sin(t * 1.3)) if drilling else rpm
            await put("FlowRateIn", q_in)
            await put("FlowRateOut", q_out)
            await put("SurfaceTorque", max(0.0, torque))
            spp = well.standpipe_pressure_mpa(q_in, md)
            await put("StandpipePressure", max(0.0, spp + random.uniform(-0.05, 0.05)) if spp > 0 else 0.0)  # ±0.05 MPa noise
            await put("ROPSurface", rop)
            await put("BitDepth", md)
            await put("HoleDepth", hole)
            await put("Hookload", w_buoyed * md - wob)
            await put("BitRotationalSpeed", max(0.0, bit_rpm))
            await put("ECD", well.ecd_kg_m3(q_in, tvd, md) if q_in > 1 else well.mud_density)
            t += dt
            await asyncio.sleep(dt)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Practice OPC UA server (report models, synthetic GSJ well)")
    ap.add_argument("--start-depth", type=float, default=1250.0, help="initial bit depth, m MD RKB")
    ap.add_argument("--influx-at", type=float, help="seconds after start when an influx (kick) begins")
    ap.add_argument("--influx-lpm", type=float, default=400.0, help="influx rate added to the return flow, L/min")
    ap.add_argument("--url", default="opc.tcp://127.0.0.1:4840/drillbotics/",
                    help="endpoint to listen on (Docker: opc.tcp://0.0.0.0:4840/drillbotics/)")
    args = ap.parse_args()
    print(f"Practice server at {args.url}  (Ctrl+C to exit)", flush=True)
    try:
        asyncio.run(serve(args.url, start_depth_m=args.start_depth, influx_at_s=args.influx_at,
                          influx_l_min=args.influx_lpm))
    except KeyboardInterrupt:
        pass
