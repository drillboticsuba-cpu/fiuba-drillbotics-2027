"""HMI hub: the state the operator interface shows, and the commands it sends back.

The control loop calls `publish()` once per cycle with the CSV row it just logged
plus a few live extras (targets, interlock, link). The hub enriches the row with
what the screens need (TVD, vertical section, mud window at the bit, torque cap,
estimated gain volume), keeps a ring buffer for the trends, an event journal and
the survey stations, and fans every row out to the connected browsers.

Commands from the HMI (safe-stop, reset, alarm acknowledge, operator targets,
zero the gain totalizer) are validated here and QUEUED: the control loop takes
them at the start of its next cycle and applies them through the safety
supervisor. The HMI never writes to OPC UA.

This module has no network code (see hmi/server.py) so it is tested directly.
"""
from __future__ import annotations

import asyncio
import json
import math
from collections import deque
from dataclasses import dataclass, field

from logging_csv.writer import utc_now_iso
from models.well import WellModel
from reporting.eow import parse_time

COMMANDS = ("safe_stop", "reset", "ack", "targets", "zero_gain")
TARGET_KEYS = {"wob_kN": "wob_sp", "rpm": "rpm_sp", "flow_Lmin": "flow_sp"}
NUMERIC_SKIP = {"time_utc", "state", "mode", "event", "alarm_level", "alarms", "layer"}


class CommandError(ValueError):
    """A command the HMI sent that cannot be accepted (bad shape, out of limits, read-only)."""


@dataclass
class Command:
    cmd: str
    args: dict = field(default_factory=dict)


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else v
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class HmiHub:
    def __init__(self, cfg: dict, well: WellModel, *, read_only: bool = False, history_rows: int | None = None,
                 csv_path: str | None = None, endpoint: str = ""):
        self.cfg = cfg
        self.well = well
        self.read_only = read_only
        self.csv_path = csv_path
        self.endpoint = endpoint or cfg.get("endpoint", "")
        hmi = cfg.get("hmi", {})
        period = float(cfg.get("loop_period_s", 1.0))
        rows = history_rows or int(float(hmi.get("history_s", 1800)) / period)
        self.history: deque[dict] = deque(maxlen=max(10, rows))
        self.journal: deque[dict] = deque(maxlen=int(hmi.get("journal_rows", 500)))
        self.surveys: list[dict] = []
        self.signals: list[dict] = []
        self.sample_hz: float | None = None
        self.acknowledged: set[str] = set()
        self.commands: list[Command] = []
        self.command_log: deque[dict] = deque(maxlen=50)
        self.gain_l = 0.0
        self.gain_warmup_s = float(cfg.get("alarms", {}).get("flow_warmup_s", 60))
        self._last_t: float | None = None
        self._last_flow_sp = None
        self._flow_sp_changed_t: float | None = None
        self._last_mode = ""
        self._subscribers: set[asyncio.Queue] = set()
        self.levels = self._levels(cfg)

    @staticmethod
    def _levels(cfg: dict) -> dict[str, str]:
        am = cfg.get("alarm_manager", {})
        return {n: lv.upper() for lv in ("info", "warning", "critical") for n in am.get(lv, [])}

    # ---------- static description for the screens ----------
    def static_info(self) -> dict:
        w, cfg = self.well, self.cfg
        lim, ml = cfg.get("limits", {}), cfg.get("measurement_limits", {})
        td = w.total_depth_md()
        plan = []
        md = 0.0
        while md <= td + 1e-6:
            plan.append({"md": round(md, 1), "tvd": round(w.tvd_at_md(md), 2), "vs": round(w.vertical_section_at_md(md), 2)})
            md += 25.0
        window = []
        for tvd in range(int(w.p["well"]["shoe_depth_tvd_m"]), int(w.p["well"]["target_depth_tvd_m"]) + 1, 25):
            window.append({"tvd": tvd, "pore": w.pore_eq_density(tvd), "frac": w.fracture_limit_eq_density(tvd)})
        layers = [{"id": L.id, "name": L.name, "lithology": L.lithology, "top_tvd": L.top_m, "bot_tvd": L.bot_m,
                   "top_md": round(w.md_at_tvd(L.top_m), 2), "ucs_MPa": L.ucs_mpa} for L in w.layers]
        return {
            "title": "Drillbotics 2027 · FIUBA",
            "read_only": self.read_only,
            "endpoint": self.endpoint,
            "sample_hz": self.sample_hz,
            "loop_period_s": float(cfg.get("loop_period_s", 1.0)),
            "limits": {k: {"min": v.get("min"), "max": v.get("max"), "max_rate": v.get("max_rate")}
                       for k, v in lim.items()},
            "measurement_limits": ml,
            "safe_state": cfg.get("safe_state", {}),
            "interlock": cfg.get("interlocks", {}).get("drilling", {}),
            "alarms": cfg.get("alarms", {}),
            "alarm_levels": self.levels,
            "watchdog_s": cfg.get("watchdog_s"),
            "link": cfg.get("link", {}),
            "modes": cfg.get("modes", {}),
            "well": {"shoe_tvd": w.p["well"]["shoe_depth_tvd_m"], "target_tvd": w.p["well"]["target_depth_tvd_m"],
                     "td_md": round(td, 1), "kop_tvd": w.p["trajectory"]["kop_tvd_m"],
                     "hold_inc_deg": w.p["trajectory"]["hold_inclination_deg"],
                     "mud_density": w.mud_density, "layers": layers, "plan": plan, "mud_window": window},
            "signals": self.signals,
        }

    # ---------- live rows ----------
    def publish(self, row: dict, extra: dict | None = None) -> dict:
        """Enrich one logged row and send it to every connected screen. Returns the enriched row."""
        r = {k: (v if k in NUMERIC_SKIP else _num(v)) for k, v in row.items()}
        r.update(extra or {})
        md = r.get("bit_depth_m")
        if md is not None:
            tvd = self.well.tvd_at_md(md)
            r["tvd_m"] = round(tvd, 3)
            r["vs_m"] = round(self.well.vertical_section_at_md(md), 3)
            r["inc_deg"] = round(self.well.inclination_deg_at_md(md), 2)
            r["pore_kgm3"] = self.well.pore_eq_density(tvd)
            r["frac_kgm3"] = self.well.fracture_limit_eq_density(tvd)
            layer = self.well.layer_at(tvd)
            r["lithology"] = f"{layer.name} · {layer.lithology}" if layer else ""
            hole = r.get("hole_depth_m")
            r["off_bottom_m"] = round(hole - md, 3) if hole is not None else None
        r["torque_cap_kNm"] = self.torque_cap(r.get("rpm_sp"))
        self._integrate_gain(r)
        r["gain_L"] = round(self.gain_l, 1)
        active = set((r.get("alarms") or "").split("|")) - {""}
        self.forget_cleared_acks(active)
        r["acknowledged"] = sorted(self.acknowledged & active)
        r["last_command"] = self.command_log[-1] if self.command_log else None
        r["clients"] = self.clients
        self._journal(r)
        self._surveys(r)
        self.history.append(r)
        self._broadcast(r)
        return r

    def torque_cap(self, rpm: float | None) -> float | None:
        t = self.cfg.get("measurement_limits", {}).get("torque", {})
        cap = t.get("max")
        p = t.get("max_power_kw")
        if p and rpm and rpm > 0:
            power_cap = p / (rpm * 2 * math.pi / 60.0)
            cap = power_cap if cap is None else min(cap, power_cap)
        return None if cap is None else round(cap, 2)

    def _integrate_gain(self, r: dict) -> None:
        """Gain totalizer from the flow balance (no pit-volume signal in the virtual case yet).

        Like the kick detector, it pauses for the warm-up after a pump-rate change: while the
        return flow catches up (or drains back) the balance is not an influx or a loss.
        """
        t = parse_time(r["time_utc"]).timestamp() if r.get("time_utc") else None
        sp = r.get("flow_sp_Lmin")
        if t is not None and (self._flow_sp_changed_t is None or sp != self._last_flow_sp):
            self._last_flow_sp, self._flow_sp_changed_t = sp, t
        steady = t is not None and t - self._flow_sp_changed_t >= self.gain_warmup_s
        r["gain_paused"] = not steady
        q_in, q_out = r.get("flow_in_Lmin"), r.get("flow_out_Lmin")
        if steady and self._last_t is not None and q_in is not None and q_out is not None:
            dt = min(5.0, max(0.0, t - self._last_t))
            self.gain_l += (q_out - q_in) / 60.0 * dt
        self._last_t = t

    def _journal(self, r: dict) -> None:
        for name in filter(None, (r.get("event") or "").split("|")):
            self.journal.append({"time_utc": r.get("time_utc"), "event": name, "level": self.levels.get(name, "INFO"),
                                 "md": r.get("bit_depth_m"), "mode": r.get("mode", ""), "state": r.get("state", "")})

    def _surveys(self, r: dict) -> None:
        mode = r.get("mode") or ""
        if self._last_mode == "SURVEYING" and mode != "SURVEYING" and r.get("bit_depth_m") is not None:
            self.surveys.append({"time_utc": r["time_utc"], "md": r["bit_depth_m"], "tvd": r.get("tvd_m"),
                                 "vs": r.get("vs_m"), "inc": r.get("inc_deg"), "source": "reference trajectory"})
        self._last_mode = mode

    # ---------- subscribers (server-sent events) ----------
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    @property
    def clients(self) -> int:
        return len(self._subscribers)

    def _broadcast(self, r: dict) -> None:
        data = json.dumps(r, default=str)
        for q in list(self._subscribers):
            if q.full():                                  # slow browser: drop its oldest row
                q.get_nowait()
            q.put_nowait(data)

    def snapshot(self) -> dict:
        return {"static": self.static_info(), "history": list(self.history), "journal": list(self.journal),
                "surveys": self.surveys, "commands": list(self.command_log), "clients": self.clients}

    # ---------- commands ----------
    def submit(self, payload: dict) -> Command:
        """Validate a command from the HMI and queue it for the control loop."""
        if self.read_only:
            raise CommandError("read-only (replay): commands are disabled")
        if not isinstance(payload, dict) or payload.get("cmd") not in COMMANDS:
            raise CommandError(f"unknown command; expected one of {', '.join(COMMANDS)}")
        cmd = payload["cmd"]
        args: dict = {}
        if cmd == "ack":
            name = payload.get("alarm", "all")
            if not isinstance(name, str) or not name:
                raise CommandError("ack needs an alarm name or 'all'")
            args["alarm"] = name
            self._ack(name)                               # presentation only: applied at once
        elif cmd == "targets":
            lim = self.cfg.get("limits", {})
            for key, sp in TARGET_KEYS.items():
                if key not in payload or payload[key] in (None, ""):
                    continue
                v = _num(payload[key])
                lo, hi = lim.get(sp, {}).get("min", 0), lim.get(sp, {}).get("max")
                if v is None or v < lo or (hi is not None and v > hi):
                    raise CommandError(f"{key} must be a number in [{lo}, {hi}]")
                args[key] = float(v)
            if not args:
                raise CommandError("targets needs at least one of " + ", ".join(TARGET_KEYS))
        elif cmd == "zero_gain":
            self.gain_l = 0.0
        c = Command(cmd, args)
        if cmd not in ("ack", "zero_gain"):
            self.commands.append(c)
        self.record_command(c, "queued" if cmd not in ("ack", "zero_gain") else "applied")
        return c

    def _ack(self, name: str) -> None:
        active = set((self.history[-1].get("alarms") or "").split("|")) - {""} if self.history else set()
        self.acknowledged |= active if name == "all" else {name}

    def take_commands(self) -> list[Command]:
        out, self.commands = self.commands, []
        return out

    def record_command(self, c: Command, result: str, detail: str = "") -> None:
        self.command_log.append({"time_utc": utc_now_iso(), "cmd": c.cmd, "args": c.args, "result": result,
                                 "detail": detail})

    def forget_cleared_acks(self, active: set[str]) -> None:
        """An acknowledged alarm that clears and comes back must be acknowledged again (ISA-18.2)."""
        self.acknowledged &= active
