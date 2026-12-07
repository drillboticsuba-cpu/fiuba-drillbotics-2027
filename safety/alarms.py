"""Detectores de eventos para el supervisor.

Se separan del control a propósito: detectan y avisan; la decisión de qué hacer
la toma el supervisor (y los umbrales los define el Equipo C).

Lección aprendida del primer prototipo con OpenLab: al arrancar las bombas, el
caudal de salida tarda en igualar al de entrada. Comparar el valor instantáneo
dispara una falsa alarma de kick/pérdida en los primeros segundos. Por eso el
monitor de caudal tiene un período de estabilización y exige persistencia.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


@dataclass
class FlowBalanceMonitor:
    """Detecta kick (sale más de lo que entra) o pérdida (sale menos)."""
    threshold_lpm: float = 180.0      # diferencia que se considera anormal
    warmup_s: float = 60.0            # tiempo para estabilizar la circulación
    persist_s: float = 5.0            # segundos seguidos fuera de rango para alarmar
    flow_change_lpm: float = 100.0    # un cambio de caudal mayor reinicia la estabilización
    _since_change: float = field(default=0.0, init=False)
    _bad_for: float = field(default=0.0, init=False)
    _last_in: float | None = field(default=None, init=False)

    def update(self, flow_in_lpm: float, flow_out_lpm: float, dt: float = 1.0) -> str | None:
        """Devuelve None, 'KICK' o 'PERDIDA'."""
        if self._last_in is None or abs(flow_in_lpm - self._last_in) > self.flow_change_lpm:
            self._since_change = 0.0      # cambió el caudal de bombas: volver a esperar
            self._bad_for = 0.0
        self._last_in = flow_in_lpm
        self._since_change += dt

        if self._since_change < self.warmup_s or flow_in_lpm <= 0:
            return None
        diff = flow_out_lpm - flow_in_lpm
        if abs(diff) > self.threshold_lpm:
            self._bad_for += dt
        else:
            self._bad_for = 0.0
        if self._bad_for >= self.persist_s:
            return "KICK" if diff > 0 else "PERDIDA"
        return None


@dataclass
class TorqueOscillationMonitor:
    """Detecta oscilaciones de torque compatibles con stick-slip."""
    window_s: int = 5
    threshold_knm: float = 1.5        # amplitud pico a pico en la ventana
    _w: deque = field(default=None, init=False)

    def __post_init__(self):
        self._w = deque(maxlen=self.window_s)

    def update(self, torque_knm: float) -> bool:
        self._w.append(torque_knm)
        if len(self._w) < self._w.maxlen:
            return False
        return (max(self._w) - min(self._w)) > self.threshold_knm
