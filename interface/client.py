"""Interfaz OPC UA: la única puerta entre nuestro sistema y el simulador.

Uso típico:
    async with PlantInterface(cfg) as plant:
        await plant.write_safe_defaults()
        valores = await plant.read_all()
        await plant.write({"rpm_sp": 120})
"""
from __future__ import annotations

import asyncio
import time

from asyncua import Client, ua

from interface.discovery import discover, specs_from_config


class PlantInterface:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.client = Client(url=cfg["endpoint"], timeout=cfg.get("timeout_s", 5))
        self.nodes = {}
        self.notes: list[str] = []
        self.specs = specs_from_config(cfg)

    async def __aenter__(self):
        await self.client.connect()
        try:
            self.nodes, self.notes = await discover(self.client.nodes.objects, self.specs)
        except Exception:
            await self.client.disconnect()
            raise
        return self

    async def __aexit__(self, *exc):
        await self.client.disconnect()

    @property
    def readable(self) -> list[str]:
        return [s.role for s in self.specs if not s.write and s.role in self.nodes]

    async def read_all(self) -> dict[str, float]:
        """Lee todas las mediciones encontradas (lectura directa; a futuro, suscripción)."""
        return {r: await self.nodes[r].read_value() for r in self.readable}

    async def write(self, setpoints: dict[str, float]) -> None:
        """Escribe set-points YA autorizados por el supervisor."""
        for role, value in setpoints.items():
            node = self.nodes.get(role)
            if node is None:
                continue
            vtype = await node.read_data_type_as_variant_type()
            if vtype == ua.VariantType.Boolean:
                value = bool(value)
            else:
                value = float(value)
            await node.write_value(ua.Variant(value, vtype))

    async def write_safe_defaults(self) -> None:
        await self.write(self.cfg["estado_seguro"])

    async def measure_latency(self, role_sp: str, role_meas: str, delta: float, timeout_s: float = 10) -> float | None:
        """Escalón chico en un set-point y cuánto tarda en verse en la medición (s)."""
        before = await self.nodes[role_meas].read_value()
        current = await self.nodes[role_sp].read_value()
        t0 = time.monotonic()
        await self.write({role_sp: current + delta})
        while time.monotonic() - t0 < timeout_s:
            if abs(await self.nodes[role_meas].read_value() - before) > 1e-6:
                return time.monotonic() - t0
            await asyncio.sleep(0.05)
        return None
