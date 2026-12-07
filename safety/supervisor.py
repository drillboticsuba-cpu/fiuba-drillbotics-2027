"""Supervisor de seguridad.

Regla de oro de la arquitectura: el controlador PROPONE set-points y el
supervisor AUTORIZA. Ninguna orden llega al simulador sin pasar por acá.

Hace cuatro cosas:
  1. Límites duros: recorta cada set-point a [mínimo, máximo].
  2. Tasa de cambio: no deja saltos más grandes que `max_rate` por segundo.
  3. Watchdog: si el lazo deja de "latir", pasa a estado seguro.
  4. Estado seguro enclavado: una vez activado, solo se sale con reset()
     explícito del operador (nunca solo).

Los límites reales los definen los equipos A, B y C (ver config/config.yaml).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class Limit:
    min: float
    max: float
    max_rate: float | None = None  # unidades por segundo; None = sin límite


@dataclass
class Event:
    t: float
    kind: str
    detail: str


@dataclass
class SafetySupervisor:
    limits: dict[str, Limit]
    safe_setpoints: dict[str, float]
    watchdog_timeout_s: float = 5.0
    clock: callable = time.monotonic
    events: list[Event] = field(default_factory=list)

    def __post_init__(self):
        self._last: dict[str, float] = dict(self.safe_setpoints)
        self._last_t: float | None = None
        self._heartbeat = self.clock()
        self.safe_state = True          # se arranca SIEMPRE en estado seguro
        self.safe_reason = "arranque"

    # ---------- construcción desde config ----------
    @classmethod
    def from_config(cls, cfg: dict) -> "SafetySupervisor":
        lim = {k: Limit(**v) for k, v in cfg["limites"].items()}
        return cls(limits=lim, safe_setpoints=dict(cfg["estado_seguro"]),
                   watchdog_timeout_s=cfg.get("watchdog_s", 5.0))

    # ---------- watchdog ----------
    def heartbeat(self) -> None:
        """El lazo de control lo llama en cada ciclo."""
        self._heartbeat = self.clock()

    def check_watchdog(self) -> bool:
        """Devuelve True si el lazo está vivo; si no, activa estado seguro."""
        if self.clock() - self._heartbeat > self.watchdog_timeout_s:
            self.trip("watchdog: el lazo de control no responde")
            return False
        return True

    # ---------- estado seguro ----------
    def trip(self, reason: str) -> None:
        if not self.safe_state:
            self._log("TRIP", reason)
        self.safe_state = True
        self.safe_reason = reason

    def reset(self, who: str = "operador") -> None:
        """Salir del estado seguro: solo por acción explícita."""
        self._log("RESET", f"estado seguro liberado por {who}")
        self.safe_state = False
        self.safe_reason = ""
        self._last_t = None  # la tasa de cambio arranca de nuevo desde valores seguros

    # ---------- filtrado de órdenes ----------
    def authorize(self, proposed: dict[str, float]) -> dict[str, float]:
        """Recibe lo que propone el control y devuelve lo que se puede enviar."""
        now = self.clock()
        self.check_watchdog()
        if self.safe_state:
            self._last = dict(self.safe_setpoints)
            self._last_t = now
            return dict(self.safe_setpoints)

        dt = 1.0 if self._last_t is None else max(1e-6, now - self._last_t)
        out: dict[str, float] = {}
        for name, value in proposed.items():
            lim = self.limits.get(name)
            if lim is None:
                self._log("RECHAZO", f"{name}: set-point sin límite definido, no se envía")
                continue
            v = min(lim.max, max(lim.min, float(value)))
            if v != value:
                self._log("RECORTE", f"{name}: {value} -> {v} (límite {lim.min}..{lim.max})")
            prev = self._last.get(name, v)
            if lim.max_rate is not None:
                step = lim.max_rate * dt
                v = min(prev + step, max(prev - step, v))   # rampa normal: no se registra como evento
            out[name] = v
        self._last.update(out)
        self._last_t = now
        return out

    def _log(self, kind: str, detail: str) -> None:
        self.events.append(Event(self.clock(), kind, detail))
