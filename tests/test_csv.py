import csv
import re

from logging_csv.writer import COLUMNS, RunLogger, utc_now_iso


def test_utc_time_iso_with_milliseconds():
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", utc_now_iso())


def test_writes_header_and_rows(tmp_path):
    p = tmp_path / "run.csv"
    with RunLogger(p) as log:
        log.write({"bit_depth_m": 2450.1, "torque_kNm": 18.4, "nonexistent_column": 1})
        log.write({"bit_depth_m": 2450.2})
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    assert list(rows[0].keys()) == COLUMNS
    assert len(rows) == 2 and rows[0]["torque_kNm"] == "18.4"
    assert rows[0]["time_utc"].endswith("Z")
