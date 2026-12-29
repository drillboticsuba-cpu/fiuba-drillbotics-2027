"""The report figures are generated from config/ and from a run CSV."""
from docs.figures.make_figures import main
from logging_csv.writer import RunLogger


def test_well_figures(tmp_path):
    paths = main(["--out", str(tmp_path)])
    assert [p.name for p in paths] == ["fig_6_1_geopressure_lithology.png", "fig_6_2b_top_drive_envelope.png"]
    assert all(p.stat().st_size > 10_000 for p in paths)


def test_run_telemetry_figure(tmp_path):
    run = tmp_path / "run.csv"
    with RunLogger(run) as log:
        for i in range(5):
            log.write({"bit_depth_m": 1250 + i * 0.01, "wob_sp_kN": 10 + i, "rpm_sp": 100, "torque_kNm": 5,
                       "spp_MPa": 6, "flow_in_Lmin": 1800, "flow_out_Lmin": 1700, "ssi": 0.1,
                       "state": "SAFE" if i == 4 else "AUTO"}, time_utc=f"2027-05-14T13:57:0{i}.000Z")
    paths = main(["--out", str(tmp_path), "--csv", str(run)])
    assert paths[-1].name == "fig_10_2_run_telemetry.png"
    assert paths[-1].stat().st_size > 10_000
