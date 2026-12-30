"""Replay a recorded run in the operator interface (read-only, no plant needed).

    python -m hmi --replay runs/drilling_timeseries.csv            # real time
    python -m hmi --replay runs/drilling_timeseries.csv --speed 10 # 10x

Useful to design the screens, to review a run with the team or the judges, and to
demo the HMI without the simulator. Commands are disabled: nothing is written anywhere.
For the live interface run `python main.py --hmi`.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
from pathlib import Path

from hmi.hub import HmiHub
from hmi.server import HmiServer
from main import load_config
from models.well import DEFAULT_PATH, WellModel


async def replay(csv_path: str, cfg: dict, speed: float = 1.0, port: int = 8080, host: str = "127.0.0.1",
                 loop_forever: bool = False, ready=None) -> HmiHub:
    rows = list(csv.DictReader(open(csv_path, encoding="utf-8")))
    if not rows:
        raise SystemExit(f"{csv_path}: no rows")
    well = WellModel.from_yaml(cfg.get("well_model", DEFAULT_PATH))
    hub = HmiHub(cfg, well, read_only=True, csv_path=csv_path, endpoint=f"replay: {Path(csv_path).name}")
    server = HmiServer(hub, host, port)
    await server.start()
    print(f"HMI replay at {server.url}  ({len(rows)} rows, {speed:g}x, read-only)")
    if ready:
        ready(server.url)
    period = float(cfg.get("loop_period_s", 1.0)) / max(speed, 1e-3)
    try:
        while True:
            for r in rows:                        # alarm levels and active alarms come from the CSV columns
                hub.publish(r, {"link_up": "LINK_LOST" not in (r.get("event") or ""), "replay": True})
                await asyncio.sleep(period)
            if not loop_forever:
                break
            hub.history.clear()
            hub.journal.clear()
            hub.surveys.clear()
            hub.gain_l = 0.0
        print("replay finished; the page stays available (Ctrl+C to exit)")
        while ready is None:                      # interactive use: keep serving the last state
            await asyncio.sleep(3600)
    finally:
        await server.stop()
    return hub


def main() -> None:
    ap = argparse.ArgumentParser(description="Replay a run CSV in the operator interface (read-only)")
    ap.add_argument("--replay", required=True, help="run CSV written by main.py or the OpenLab sandbox")
    ap.add_argument("--config", default="config/config.yaml")
    ap.add_argument("--speed", type=float, default=1.0, help="playback speed (1 = real time)")
    ap.add_argument("--port", type=int, help="default: hmi.port in the config (8080)")
    ap.add_argument("--host", help="default: hmi.host in the config (127.0.0.1)")
    ap.add_argument("--loop", action="store_true", help="start again at the end (demo stand)")
    args = ap.parse_args()
    cfg = load_config(args.config)
    hmi = cfg.get("hmi", {})
    try:
        asyncio.run(replay(args.replay, cfg, args.speed, args.port or int(hmi.get("port", 8080)),
                           args.host or hmi.get("host", "127.0.0.1"), args.loop))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
