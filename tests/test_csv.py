import csv
import re

from logging_csv.writer import COLUMNAS, RunLogger, utc_now_iso


def test_hora_utc_iso_con_milisegundos():
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", utc_now_iso())


def test_escribe_encabezado_y_filas(tmp_path):
    p = tmp_path / "corrida.csv"
    with RunLogger(p) as log:
        log.write({"bit_depth_m": 2450.1, "torque_kNm": 18.4, "columna_que_no_existe": 1})
        log.write({"bit_depth_m": 2450.2})
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    assert list(rows[0].keys()) == COLUMNAS
    assert len(rows) == 2 and rows[0]["torque_kNm"] == "18.4"
    assert rows[0]["time_utc"].endswith("Z")
