"""Registro de la corrida en CSV.

Requisito de la guía 2027 (§7.2): CSV a 1 Hz como mínimo, hora UTC ISO-8601 con
milisegundos. Cuando el comité publique la plantilla oficial, se cargan acá sus
columnas exactas (COLUMNAS) y nada más del código cambia.

La carpeta se llama logging_csv (y no logging) para no tapar el módulo
`logging` de Python.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

# Provisorio hasta tener la plantilla oficial de Drillbotics.
COLUMNAS = [
    "time_utc", "bit_depth_m", "hole_depth_m", "wob_kN", "rpm", "torque_kNm",
    "spp_MPa", "flow_in_Lmin", "flow_out_Lmin", "rop_mh", "hookload_kN",
    "wob_sp_kN", "rpm_sp", "flow_sp_Lmin", "estado", "evento",
]


def utc_now_iso() -> str:
    """Hora actual en UTC, ISO-8601 con milisegundos y sufijo Z."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class RunLogger:
    def __init__(self, path: str | Path, columns: list[str] | None = None):
        self.path = Path(path)
        self.columns = columns or COLUMNAS
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(self.path, "w", newline="", encoding="utf-8")
        self._w = csv.DictWriter(self._f, fieldnames=self.columns, extrasaction="ignore")
        self._w.writeheader()

    def write(self, row: dict, time_utc: str | None = None) -> None:
        row = dict(row)
        row.setdefault("time_utc", time_utc or utc_now_iso())
        self._w.writerow(row)
        self._f.flush()          # si el programa se corta, lo escrito queda en disco

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
