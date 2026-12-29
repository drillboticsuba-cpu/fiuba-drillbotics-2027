"""The OpenLab sandbox loop, driven by a fake simulator (no credentials, no network)."""
import csv
import math
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from logging_csv.writer import COLUMNS
from main import load_config
from reporting import eow
from sandbox.openlab.runner import RESULTS, run

T0 = datetime(2027, 3, 1, 12, 0, 0, tzinfo=timezone.utc)


class FakeSim:
    """Mimics the openlab Simulation API used by the runner (SI units)."""

    def __init__(self, bottom=1300.0, torque_per_kn=120.0, ecd=1250.0, slow_s=0.0, fail_at=None, drop=()):
        self.setpoints = SimpleNamespace(FlowRateIn=0.0, SurfaceRPM=0.0, DesiredWOB=None,
                                         WOBAutoDriller=False, TopOfStringVelocity=0.0)
        self.results = SimpleNamespace(**{tag: {} for tag, _ in RESULTS.values()})
        self.bottom, self.depth, self.q_in, self.q_out = bottom, bottom - 50.0, 0.0, 0.0
        self.torque_per_kn, self.ecd, self.slow_s, self.fail_at, self.drop = torque_per_kn, ecd, slow_s, fail_at, drop
        self.stopped, self.applied = False, []

    def current_setpoints(self):
        return vars(self.setpoints)

    def step(self, t):
        if t == self.fail_at:
            raise RuntimeError("OpenLab timeout")
        time.sleep(self.slow_s)                         # a slow HTTP step must not change sim time
        sp = self.setpoints
        self.applied.append(dict(vars(sp)))
        self.q_in += (sp.FlowRateIn - self.q_in) * 0.5
        self.q_out += (self.q_in - self.q_out) * 0.07
        on_bottom = self.depth >= self.bottom - 0.05
        wob = (sp.DesiredWOB or 0.0) if (on_bottom and sp.WOBAutoDriller) else 0.0
        rop = 2e-7 * wob * sp.SurfaceRPM if sp.SurfaceRPM > 0 else 0.0           # m/s, toy
        if not on_bottom:
            self.depth = min(self.bottom, self.depth + sp.TopOfStringVelocity)
        else:
            self.depth += rop
            self.bottom = max(self.bottom, self.depth)
        torque = self.torque_per_kn * wob / 1000 + 300 * sp.SurfaceRPM + 200 * math.sin(1.3 * t)
        values = {"BitDepth": self.depth, "TD": self.bottom, "SPP": 2.0 * (self.q_in * 60000) ** 2,
                  "SurfaceTorque": max(0.0, torque), "InstantaneousROP": rop, "HookLoad": 9e5 - wob,
                  "FlowRateIn": self.q_in, "FlowRateOut": self.q_out, "WOB": wob,
                  "SurfaceRPM": sp.SurfaceRPM, "DownholeECD": self.ecd}
        for tag, v in values.items():
            if tag not in self.drop:
                getattr(self.results, tag)[t] = v

    def get_results(self, t, tags):
        tags.append("Connection")                       # the real client mutates the list it gets

    def stop(self):
        self.stopped = True


def go(tmp_path, sim, **kw):
    out = tmp_path / "openlab.csv"
    sup = run(sim, 1300.0, load_config(), csv_path=str(out), start_utc=T0, echo=lambda *_: None, **kw)
    return sup, list(csv.DictReader(open(out, encoding="utf-8")))


def test_tags_bottom_drills_and_logs_like_main(tmp_path):
    sim = FakeSim()
    sup, rows = go(tmp_path, sim, seconds=60)
    assert list(rows[0].keys()) == COLUMNS                              # same CSV as main.py
    on_bottom = next(i for i, r in enumerate(rows) if "ON_BOTTOM" in r["event"])
    assert 90 <= on_bottom <= 110                                       # 50 m at 0.5 m/s
    assert len(rows) == on_bottom + 60
    assert {r["mode"] for r in rows[:on_bottom]} == {"OFF_BOTTOM"}      # approach while tagging
    assert rows[-1]["mode"] == "ROTARY_DRILLING"
    assert all(r["state"] == "AUTO" for r in rows) and not any(e.kind == "TRIP" for e in sup.events)
    assert float(rows[-1]["bit_depth_m"]) > 1300.0 and rows[-1]["layer"] == "1" and rows[-1]["ccs_MPa"]
    assert rows[-1]["mse_MPa"] and float(rows[-1]["wob_kN"]) > 0       # downhole WOB logged
    assert sim.stopped and sim.setpoints.WOBAutoDriller is False and sim.setpoints.DesiredWOB == 0
    integrity = eow.check_integrity(rows)                              # simulated 1 Hz timestamps
    assert integrity["ok"] and integrity["max_gap_s"] == 1.0


def test_setpoints_follow_config_limits_in_simulated_time(tmp_path):
    sim = FakeSim(slow_s=0.002)
    _, rows = go(tmp_path, sim, seconds=40, wob_target_kN=500.0)       # asks for far more than allowed
    wob = [float(r["wob_sp_kN"]) for r in rows]
    rpm = [float(r["rpm_sp"]) for r in rows]
    assert max(wob) <= 95.6 and max(rpm) <= 180
    assert max(b - a for a, b in zip(wob, wob[1:], strict=False)) <= 5.0 + 1e-9    # 5 kN per SIMULATED second
    assert max(b - a for a, b in zip(rpm, rpm[1:], strict=False)) <= 10.0 + 1e-9
    assert rows[0]["rpm_sp"] == "10.0"                                 # tagging also goes through the ramp


def test_torque_limit_trips_and_stops_safe(tmp_path):
    sim = FakeSim(torque_per_kn=1500.0)                                 # torque grows fast with WOB
    sup, rows = go(tmp_path, sim, seconds=200)
    trip = next(i for i, r in enumerate(rows) if r["state"] == "SAFE")
    assert "LIMIT_TORQUE" in rows[trip]["event"] and rows[trip]["alarm_level"] == "CRITICAL"
    assert len(rows) - trip <= 11                                       # stops 10 s after the trip
    assert sim.applied[-1]["DesiredWOB"] == 0 and sim.applied[-1]["TopOfStringVelocity"] == 0.0
    assert sim.stopped and any("torque" in e.detail for e in sup.events if e.kind == "TRIP")
    from edge_ai.explain import explain_event, validate, verify_grounding
    doc = explain_event(rows, trip, "LIMIT_TORQUE", load_config())
    validate(doc)
    assert verify_grounding(doc, rows) == []
    assert f"at {round(float(rows[trip - 1]['rpm_sp']), 2)} rev/min" in doc["explanation"]   # not the safe 0


@pytest.mark.parametrize("geopressure, trips", [(False, False), (True, True)])
def test_geopressure_only_on_request(tmp_path, geopressure, trips):
    sim = FakeSim(ecd=950.0)                                            # below the GSJ pore pressure (1000 at 1300 m)
    _, rows = go(tmp_path, sim, seconds=30, geopressure=geopressure)
    assert any("KICK_RISK" in r["event"] for r in rows) is trips
    assert rows[-1]["ecd_kgm3"] == "950.0"                             # logged either way


def test_missing_results_trip(tmp_path):
    sup, rows = go(tmp_path, FakeSim(drop={"FlowRateOut"}), seconds=30)
    assert rows[0]["state"] == "SAFE" and "missing OpenLab results" in sup.safe_reason


def test_simulation_always_stopped_on_error(tmp_path):
    sim = FakeSim(fail_at=5)
    with pytest.raises(RuntimeError):
        go(tmp_path, sim, seconds=30)
    assert sim.stopped and sim.setpoints.DesiredWOB == 0
