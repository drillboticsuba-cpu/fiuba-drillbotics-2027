"""Operator interface: hub, local HTTP server, live loop integration, replay, offline page."""
import asyncio
import csv
import json
import re
from pathlib import Path

import pytest

from control.example import SimpleController
from hmi.__main__ import replay
from hmi.hub import CommandError, HmiHub
from hmi.server import STATIC, HmiServer
from main import apply_commands, load_config, run
from models.well import WellModel
from safety.supervisor import SafetySupervisor
from tests.test_interface import cfg_for, with_server


@pytest.fixture
def cfg():
    return load_config()


@pytest.fixture
def hub(cfg):
    return HmiHub(cfg, WellModel.from_yaml())


def row(t: int, **kw) -> dict:
    base = {"time_utc": f"2027-05-14T13:{t // 60:02d}:{t % 60:02d}.000Z", "bit_depth_m": 1573.35, "hole_depth_m": 1573.45,
            "flow_in_Lmin": 1800.0, "flow_out_Lmin": 1800.0, "flow_sp_Lmin": 1800.0, "rpm_sp": 120.0,
            "state": "AUTO", "mode": "ROTARY_DRILLING", "event": "", "alarms": ""}
    return {**base, **kw}


async def http(port, method, path, body=None, headers=None, read_all=True):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    data = b"" if body is None else json.dumps(body).encode()
    hdr = {"Host": f"127.0.0.1:{port}", "Content-Length": str(len(data)), **(headers or {})}
    writer.write(f"{method} {path} HTTP/1.1\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in hdr.items()).encode()
                 + b"\r\n" + data)
    await writer.drain()
    head = (await reader.readuntil(b"\r\n\r\n")).decode()
    status = int(head.split(" ", 2)[1])
    headers_out = {ln.split(":", 1)[0].lower(): ln.split(":", 1)[1].strip() for ln in head.split("\r\n")[1:] if ":" in ln}
    if not read_all:
        return status, headers_out, reader, writer
    payload = await reader.read()
    writer.close()
    return status, headers_out, payload


# ---------- hub ----------
def test_hub_enriches_rows(hub):
    r = hub.publish(row(0))
    assert r["tvd_m"] == pytest.approx(1550.0, abs=0.01)                 # layer-2 top: MD 1573.35 = TVD 1550
    assert r["vs_m"] > 0 and r["inc_deg"] == pytest.approx(30.0)
    assert r["off_bottom_m"] == pytest.approx(0.1)
    assert r["torque_cap_kNm"] == pytest.approx(36.0)                   # knee at 120 rev/min
    assert hub.torque_cap(200.0) == pytest.approx(21.6, abs=0.05)       # constant power above the knee
    assert r["pore_kgm3"] < r["frac_kgm3"] and "Bajo Barreal" in r["lithology"]


def test_gain_totalizer_pauses_after_pump_change(hub):
    hub.publish(row(0, flow_out_Lmin=1900.0))
    hub.publish(row(59, flow_out_Lmin=1900.0))
    assert hub.gain_l == 0.0                                            # warm-up after the first set-point
    hub.publish(row(60, flow_out_Lmin=1900.0))
    hub.publish(row(61, flow_out_Lmin=1900.0))
    assert hub.gain_l == pytest.approx(2 * 100 / 60.0)                  # 100 L/min for 2 s
    r = hub.publish(row(62, flow_sp_Lmin=1500.0, flow_out_Lmin=1900.0))  # pump change: paused again
    assert r["gain_paused"] and hub.gain_l == pytest.approx(2 * 100 / 60.0)
    hub.submit({"cmd": "zero_gain"})
    assert hub.gain_l == 0.0


def test_journal_acknowledge_and_surveys(hub):
    hub.publish(row(0, event="KICK|TRIP", alarms="KICK|TRIP", state="SAFE", mode="SAFE"))
    assert [(j["event"], j["level"]) for j in hub.journal] == [("KICK", "CRITICAL"), ("TRIP", "CRITICAL")]
    hub.submit({"cmd": "ack", "alarm": "KICK"})
    assert hub.publish(row(1, alarms="KICK|TRIP", state="SAFE"))["acknowledged"] == ["KICK"]
    hub.publish(row(2, alarms="TRIP", state="SAFE"))                     # KICK cleared...
    assert hub.publish(row(3, alarms="KICK|TRIP", state="SAFE"))["acknowledged"] == []   # ...back: ack again
    hub.publish(row(4, mode="SURVEYING"))
    hub.publish(row(5, mode="OFF_BOTTOM"))
    assert len(hub.surveys) == 1 and hub.surveys[0]["md"] == 1573.35


def test_command_validation(hub, cfg):
    with pytest.raises(CommandError):
        hub.submit({"cmd": "drill_faster"})
    with pytest.raises(CommandError):
        hub.submit({"cmd": "targets", "wob_kN": 500})                     # above the 95.6 kN limit
    with pytest.raises(CommandError):
        hub.submit({"cmd": "targets"})
    c = hub.submit({"cmd": "targets", "wob_kN": 60, "rpm": "110"})
    assert c.args == {"wob_kN": 60.0, "rpm": 110.0}
    hub.submit({"cmd": "safe_stop"})
    hub.submit({"cmd": "ack", "alarm": "all"})                           # presentation only: not queued
    assert [c.cmd for c in hub.take_commands()] == ["targets", "safe_stop"] and hub.take_commands() == []
    ro = HmiHub(cfg, WellModel.from_yaml(), read_only=True)
    with pytest.raises(CommandError, match="read-only"):
        ro.submit({"cmd": "safe_stop"})


def test_commands_go_through_the_supervisor(hub, cfg):
    sup, ctrl = SafetySupervisor.from_config(cfg), SimpleController()
    sup.reset("test")
    hub.submit({"cmd": "safe_stop"})
    assert apply_commands(hub, sup, ctrl, link_up=True) == ["SAFE_STOP"] and sup.safe_state
    hub.submit({"cmd": "reset"})
    apply_commands(hub, sup, ctrl, link_up=False)                        # no reset while the link is down
    assert sup.safe_state and hub.command_log[-1]["result"] == "rejected"
    hub.submit({"cmd": "reset"})
    apply_commands(hub, sup, ctrl, link_up=True)
    assert not sup.safe_state
    hub.submit({"cmd": "targets", "wob_kN": 40, "flow_Lmin": 2000})
    assert apply_commands(hub, sup, ctrl, link_up=True) == ["TARGETS"]
    assert ctrl.wob_target_kN == 40 and ctrl.flow_Lmin == 2000


# ---------- page: works offline, nothing from outside ----------
def test_page_loads_nothing_from_outside():
    files = list(STATIC.glob("*.html")) + list(STATIC.glob("*.js")) + list(STATIC.glob("*.css"))
    assert {f.name for f in files} >= {"index.html", "hmi.js", "charts.js", "hmi.css"}
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"(https?:)?//[a-z0-9.-]+\.[a-z]{2,}/", text, re.I), f"external URL in {f.name}"
        assert "@import" not in text and "fonts.googleapis" not in text
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'style="' not in html and not re.search(r"<script>(?!</script>)", html)   # CSP: no inline code
    assert (STATIC / "fiuba-logo.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


# ---------- HTTP server ----------
def test_server_routes_and_security(hub, tmp_path):
    csv_path = tmp_path / "run.csv"
    hub.csv_path = str(csv_path)

    async def scenario():
        server = HmiServer(hub, "127.0.0.1", 0)
        await server.start()
        p = server.port
        try:
            st, h, body = await http(p, "GET", "/")
            assert st == 200 and b"DRILLBOTICS" in body and "default-src 'self'" in h["content-security-policy"]
            assert (await http(p, "GET", "/static/hmi.js"))[0] == 200
            assert (await http(p, "GET", "/static/../server.py"))[0] == 404
            assert (await http(p, "GET", "/nope"))[0] == 404
            assert (await http(p, "GET", "/api/eow"))[0] == 409             # no CSV yet
            st, _, body = await http(p, "POST", "/api/command", {"cmd": "safe_stop"},
                                     {"Content-Type": "application/json", "Origin": "http://elsewhere.example"})
            assert st == 403 and b"cross-origin" in body
            st, _, _ = await http(p, "POST", "/api/command", {"cmd": "safe_stop"}, {"Content-Type": "text/plain"})
            assert st == 415
            st, _, body = await http(p, "POST", "/api/command", {"cmd": "safe_stop"},
                                     {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{p}"})
            assert st == 200 and json.loads(body)["cmd"] == "safe_stop"
            # live stream: a published row reaches the browser
            st, h, reader, writer = await http(p, "GET", "/api/stream", read_all=False)
            assert st == 200 and h["content-type"] == "text/event-stream"
            await reader.readuntil(b"retry: 2000\n\n")
            await asyncio.sleep(0.05)
            hub.publish(row(0, event="KICK|TRIP", alarms="KICK|TRIP", state="SAFE"))
            line = await asyncio.wait_for(reader.readuntil(b"\n\n"), 5)
            assert json.loads(line[len(b"data: "):])["tvd_m"] == pytest.approx(1550.0, abs=0.01)
            writer.close()
            snap = json.loads((await http(p, "GET", "/api/state"))[2])
            assert snap["history"] and snap["static"]["well"]["plan"] and snap["commands"][-1]["cmd"] == "safe_stop"
        finally:
            await server.stop()
    asyncio.run(scenario())


# ---------- live loop with the HMI ----------
def test_live_loop_waits_for_operator_reset_and_obeys_safe_stop(tmp_path):
    out = tmp_path / "run.csv"
    seen = {}

    async def t(url):
        cfg = cfg_for(url)
        cfg["loop_period_s"] = 0.1
        ports = asyncio.Queue()
        loop_task = asyncio.create_task(run(cfg, 6.0, str(out), hmi_port=0,
                                            hmi_ready=lambda u: ports.put_nowait(int(u.rsplit(":", 1)[1].strip("/")))))
        port = await asyncio.wait_for(ports.get(), 15)
        json_hdr = {"Content-Type": "application/json"}
        await asyncio.sleep(0.6)
        snap = json.loads((await http(port, "GET", "/api/state"))[2])
        seen["before_reset"] = {r["state"] for r in snap["history"]}
        seen["signals"] = len(snap["static"]["signals"])
        assert (await http(port, "POST", "/api/command", {"cmd": "reset"}, json_hdr))[0] == 200
        await asyncio.sleep(1.5)
        assert (await http(port, "POST", "/api/command", {"cmd": "safe_stop"}, json_hdr))[0] == 200
        await asyncio.sleep(0.6)
        eow = json.loads((await http(port, "GET", "/api/eow"))[2])
        seen["eow_ok"] = eow["integrity"]["ok"]
        st, _, body = await http(port, "GET", "/api/explain?event=SAFE_STOP")
        seen["explain"] = (st, json.loads(body).get("grounded"))
        return await loop_task

    sup = with_server(t)
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert seen["before_reset"] == {"SAFE"}                              # nothing moves before the operator
    assert seen["signals"] == 14
    events = [e for r in rows for e in r["event"].split("|") if e]
    assert events.index("RESET") < events.index("SAFE_STOP") < events.index("TRIP")
    assert rows[-1]["state"] == "SAFE" and "operator safe-stop" in sup.safe_reason
    assert seen["eow_ok"] and seen["explain"] == (200, True)


# ---------- replay ----------
def test_replay_is_read_only(tmp_path, cfg):
    src = tmp_path / "rec.csv"
    rows = [row(i, event="KICK|TRIP" if i == 3 else "", state="SAFE" if i >= 3 else "AUTO") for i in range(6)]
    with open(src, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    async def scenario():
        result = {}

        async def probe(port):
            await asyncio.sleep(0.05)
            st, _, body = await http(port, "POST", "/api/command", {"cmd": "safe_stop"}, {"Content-Type": "application/json"})
            result["cmd"] = (st, json.loads(body)["error"])
        ports = asyncio.Queue()
        task = asyncio.create_task(replay(str(src), cfg, speed=10.0, port=0,
                                          ready=lambda u: ports.put_nowait(int(u.rsplit(":", 1)[1].strip("/")))))
        await probe(await asyncio.wait_for(ports.get(), 5))
        hub = await asyncio.wait_for(task, 10)
        return hub, result
    hub, result = asyncio.run(scenario())
    assert len(hub.history) == 6 and hub.read_only
    assert result["cmd"][0] == 403 and "read-only" in result["cmd"][1]
    assert [j["event"] for j in hub.journal] == ["KICK", "TRIP"]


def test_hmi_package_stays_out_of_edge_ai():
    """Edge-AI must not import the HMI (it is read-only and must not reach the loop)."""
    for f in Path("edge_ai").glob("*.py"):
        assert "hmi" not in re.findall(r"^\s*(?:from|import)\s+(\w+)", f.read_text(encoding="utf-8"), re.M)
