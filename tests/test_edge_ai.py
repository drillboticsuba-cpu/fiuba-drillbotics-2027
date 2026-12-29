import ast
import copy
import json
import math
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

from edge_ai import explain as ex
from edge_ai.rig_state import describe, rig_state
from tests.test_eow import base, link_drop, stamp, write_run

CFG = yaml.safe_load(Path("config/config.yaml").read_text(encoding="utf-8"))


def stick_slip(i, row):
    row["bit_rpm"] = 120 * (1 + (0.9 if i >= 8 else 0.1) * math.sin(i))
    row["ssi"] = 1.05 if i >= 12 else 0.1
    if i >= 12:
        row["event"], row["alarms"], row["alarm_level"] = "STICK_SLIP", "STICK_SLIP", "CRITICAL"


@pytest.mark.parametrize("change, state", [
    ({}, "DRILLING"), ({"rop_mh": 0}, "ROTATING_OFF_BOTTOM"), ({"rop_mh": 0, "rpm_sp": 0}, "CIRCULATING"),
    ({"rop_mh": 0, "rpm_sp": 0, "flow_in_Lmin": 0}, "STATIC"), ({"state": "SAFE"}, "SAFE_STATE"),
    ({"state": "SAFE", "event": "LINK_LOST"}, "LINK_DOWN"),
])
def test_rig_state(change, state):
    row = {k: str(v) for k, v in base(0).items()}
    row.update({k: str(v) for k, v in change.items()})
    assert rig_state(row) == state


def test_describe_is_readable():
    row = {k: str(v) for k, v in base(0).items()} | {"time_utc": stamp(0)}
    text = describe(row)
    assert text.startswith(stamp(0)) and "DRILLING at 1250.00 m (layer 1)" in text and "WOB 50.0 kN" in text


def test_explain_stick_slip_is_valid_and_grounded(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=stick_slip)
    (i,) = ex.occurrences(rows, "STICK_SLIP")
    doc = ex.explain_event(rows, i, "STICK_SLIP", CFG, csv_name="run.csv")
    ex.validate(doc)
    assert ex.verify_grounding(doc, rows) == []
    assert doc["event"] == {"name": "STICK_SLIP", "level": "CRITICAL", "time_utc": stamp(12), "row_index": 12}
    assert doc["rig_state"] == {"before": "DRILLING", "at": "DRILLING", "after": "DRILLING"}
    bit = [float(r["bit_rpm"]) for r in rows[:13]]
    assert f"between {round(min(bit), 2)} and {round(max(bit), 2)}" in doc["explanation"]
    assert "SSI reached 1.05" in doc["explanation"] and doc["recommended_actions"]
    assert doc["inference_ms"] < 100                               # edge budget, generous


def test_explain_link_loss_measures_the_outage(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=link_drop)
    docs = ex.explain_all(rows, CFG)
    assert [d["event"]["name"] for d in docs] == ["LINK_LOST", "TRIP"]
    for d in docs:
        ex.validate(d)
        assert ex.verify_grounding(d, rows) == []
    assert docs[0]["rig_state"]["before"] == "DRILLING" and docs[0]["rig_state"]["at"] == "LINK_DOWN"
    assert "Logged together with: TRIP" in docs[0]["explanation"]


def test_tampered_numbers_are_caught(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=stick_slip)
    doc = ex.explain_event(rows, 12, "STICK_SLIP", CFG)
    bad = copy.deepcopy(doc)
    bad["evidence"][0]["value"] += 1.0
    bad["statistics"][1]["value"] = 999.0
    bad["grounding"]["time_range"][1] = stamp(3600)
    problems = ex.verify_grounding(bad, rows)
    assert len(problems) == 3
    wrong_event = copy.deepcopy(doc)
    wrong_event["event"]["row_index"] = 3
    assert ex.verify_grounding(wrong_event, rows)


def test_schema_rejects_bad_documents(tmp_path):
    rows = write_run(tmp_path / "run.csv", edit=stick_slip)
    doc = ex.explain_event(rows, 12, "STICK_SLIP", CFG)
    for mutate in (lambda d: d.pop("evidence"), lambda d: d["event"].update(level="SEVERE"),
                   lambda d: d.update(extra=1), lambda d: d["event"].update(time_utc="2027-03-01 12:00")):
        bad = copy.deepcopy(doc)
        mutate(bad)
        with pytest.raises(jsonschema.ValidationError):
            ex.validate(bad)


def test_cli_explains_every_event(tmp_path):
    write_run(tmp_path / "run.csv", edit=link_drop)
    out = tmp_path / "expl.json"
    ex.main(["--csv", str(tmp_path / "run.csv"), "--all", "--out", str(out)])
    assert [d["event"]["name"] for d in json.loads(out.read_text(encoding="utf-8"))] == ["LINK_LOST", "TRIP"]
    with pytest.raises(SystemExit):
        ex.main(["--csv", str(tmp_path / "run.csv"), "--event", "KICK"])


FORBIDDEN = ("asyncua", "interface", "main", "control", "safety.supervisor")


def test_edge_ai_is_read_only_by_construction():
    """No module of edge_ai may import the OPC UA client, the loop, the controller or the supervisor."""
    for path in Path("edge_ai").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert not any(n == f or n.startswith(f + ".") for f in FORBIDDEN), f"{path} imports {n}"
    code = "import sys, edge_ai.explain, edge_ai.rig_state; print(sorted(m for m in sys.modules if m.split('.')[0] in %r))"
    out = subprocess.run([sys.executable, "-c", code % (FORBIDDEN,)], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_rig_state_uses_logged_mode():
    base = {"state": "AUTO", "rop_mh": "0", "wob_sp_kN": "0", "rpm_sp": "0", "flow_in_Lmin": "1500"}
    assert rig_state({**base, "mode": "SURVEYING"}) == "SURVEYING"
    assert rig_state({**base, "mode": "ROTARY_DRILLING"}) == "CIRCULATING"     # values decide the rest
    assert rig_state({**base, "mode": "SURVEYING", "state": "SAFE"}) == "SAFE_STATE"
