import json
from datetime import datetime, timedelta, timezone

import pytest

from logging_csv.writer import RunLogger
from main import load_config
from reporting import eow

T0 = datetime(2027, 3, 1, 12, 0, 0, tzinfo=timezone.utc)


def stamp(s: float) -> str:
    return (T0 + timedelta(seconds=s)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def base(i):
    return {"bit_depth_m": 1250 + 0.01 * i, "hole_depth_m": 1250 + 0.01 * i, "torque_kNm": 10 + (i == 5) * 20,
            "spp_MPa": 7.0, "flow_in_Lmin": 1800, "flow_out_Lmin": 1800, "rop_mh": 36.0, "wob_sp_kN": 50,
            "rpm_sp": 120, "flow_sp_Lmin": 1800, "layer": "1", "ccs_MPa": 41.0, "mse_MPa": 164.0, "ssi": 0.1,
            "state": "AUTO", "event": "", "alarm_level": "", "alarms": "", "rtt_ms": 1.0, "link_age_s": 0.2}


def write_run(path, n=20, edit=None, times=None):
    with RunLogger(path) as log:
        for i in range(n):
            row = base(i)
            if edit:
                edit(i, row)
            log.write(row, time_utc=times[i] if times else stamp(i))
    return eow.load_rows(path)


def link_drop(i, row):
    if 10 <= i < 14:                       # link lost for 4 s, then restored (still SAFE)
        row.update(state="SAFE", rop_mh=0, mse_MPa="", event="LINK_LOST|TRIP" if i == 10 else "LINK_LOST",
                   alarm_level="CRITICAL", alarms="LINK_LOST|TRIP" if i < 13 else "LINK_LOST", rtt_ms="")
    elif i >= 14:
        row.update(state="SAFE", rop_mh=0, mse_MPa="", alarm_level="", alarms="")


def test_integrity_pass_and_failures(tmp_path):
    rows = write_run(tmp_path / "a.csv")
    ok = eow.check_integrity(rows)
    assert ok["ok"] and ok["monotonic"] and ok["mean_rate_hz"] == pytest.approx(1.0) and ok["slow_gaps"] == 0

    slow = write_run(tmp_path / "b.csv", times=[stamp(i * 1.5) for i in range(20)])
    assert not eow.check_integrity(slow)["ok"]                    # 0.67 Hz < 1 Hz

    one_gap = write_run(tmp_path / "c.csv", times=[stamp(i if i < 10 else i + 0.5) for i in range(20)])
    r = eow.check_integrity(one_gap)
    assert r["slow_gaps"] == 1 and r["ok"]                        # reported, not fatal on its own

    bad = write_run(tmp_path / "d.csv", times=[stamp(i)[:-5] + "Z" for i in range(20)])   # no milliseconds
    assert eow.check_integrity(bad)["bad_timestamps"] == 20 and not eow.check_integrity(bad)["ok"]


def test_summary_kpis_trips_alarms_link(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=link_drop)
    s = eow.summarize(rows, load_config())
    assert s["depth"]["footage_m"] == pytest.approx(0.19)
    assert s["time"]["drilling_s"] == pytest.approx(10.0)
    assert s["rop"]["average_mh"] == pytest.approx(0.19 / (10 / 3600), rel=1e-3)
    assert s["time"]["safe_s"] == pytest.approx(10.0)
    assert [t["time_utc"] for t in s["trips"]] == [stamp(10)] and "LINK_LOST" in s["trips"][0]["events"]
    names = [(e["name"], e["level"], e["duration_s"]) for e in s["alarms"]["episodes"]]
    assert names == [("LINK_LOST", "CRITICAL", 4.0), ("TRIP", "CRITICAL", 3.0)]
    assert s["link"]["down_s"] == pytest.approx(4.0)
    assert s["limits"]["torque_kNm"]["value"] == 30 and s["limits"]["torque_kNm"]["within"]
    assert s["limits"]["torque_kNm"]["margin_pct"] == pytest.approx(16.7, abs=0.1)
    assert s["by_layer"]["1"]["efficiency_ccs_over_mse"] == pytest.approx(41 / 164, abs=1e-3)


def test_limit_violation_is_flagged(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=lambda i, r: r.update(spp_MPa=29.5) if i == 3 else None)
    lim = eow.summarize(rows, load_config())["limits"]["spp_MPa"]
    assert lim["within"] is False and lim["margin_pct"] < 0


def test_cli_writes_report_and_json(tmp_path):
    write_run(tmp_path / "run.csv", edit=link_drop)
    out = tmp_path / "eow"
    eow.main(["--csv", str(tmp_path / "run.csv"), "--out", str(out), "--strict"])
    md = (out / "eow_report.md").read_text(encoding="utf-8")
    assert "**PASS**" in md and "LINK_LOST" in md and "fig_10_2_run_telemetry.png" in md
    assert (out / "fig_10_2_run_telemetry.png").stat().st_size > 10_000
    summary = json.loads((out / "eow_summary.json").read_text(encoding="utf-8"))
    assert summary["integrity"]["ok"] and len(summary["trips"]) == 1


def test_cli_strict_fails_on_bad_csv(tmp_path):
    write_run(tmp_path / "run.csv", times=[stamp(i * 2) for i in range(20)])
    with pytest.raises(SystemExit):
        eow.main(["--csv", str(tmp_path / "run.csv"), "--out", str(tmp_path / "eow"), "--strict", "--no-figure"])
