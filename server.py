"""Car dashboard server: owns the OBD scanner, records drives, runs the used-car check, and serves
the dashboard + JSON API. Read-only: it never clears codes or changes anything in the car.

    ./run.sh                        # real car: scanner over Bluetooth LE, connected from Chrome
    ./run.sh --simulate             # fake diesel car, for trying things without a car
    ./run.sh --simulate petrol      # fake petrol car that looks recently "cleaned up"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse

from obdcar.bridge import Bridge, BridgeELM
from obdcar.db import DB
from obdcar.elm import ELM327, AdapterLost
from obdcar.logger import CarLogger
from obdcar.sensors import PID_NAMES, sensor_meta
from obdcar.sim import SimulatedELM
from obdcar.usedcar import UsedCarCheck

ROOT = Path(__file__).parent

p = argparse.ArgumentParser()
p.add_argument("--simulate", nargs="?", const="diesel", choices=["diesel", "petrol"],
               help="use a fake car instead of the scanner (diesel or petrol)")
p.add_argument("--car-name", default=os.environ.get("CAR_NAME", ""), help='shown in the dashboard header, e.g. "Maruti Swift 2019"')
p.add_argument("--transport", choices=["ble", "serial"], default="ble",
               help="ble: scanner's 'OBD BLE' mode via Chrome (default); serial: Bluetooth Classic /dev/cu.OBDII")
p.add_argument("--serial", default="/dev/cu.OBDII", help="scanner serial port for --transport serial (e.g. COM5 on Windows)")
p.add_argument("--bt-address", default=None, help="macOS only: scanner's Bluetooth address, to auto-connect with blueutil")
p.add_argument("--db", help="SQLite file (default data/car.db, or data/sim.db with --simulate)")
p.add_argument("--host", default="127.0.0.1")
p.add_argument("--port", type=int, default=8000)
p.add_argument("--no-browser", action="store_true")
args = p.parse_args()

db = DB(Path(args.db) if args.db else ROOT / "data" / (f"sim-{args.simulate}.db" if args.simulate else "car.db"))
TRANSPORT = "sim" if args.simulate else args.transport
bridge = Bridge()
if TRANSPORT == "sim":
    elm = SimulatedELM(args.simulate)
elif TRANSPORT == "ble":
    elm = BridgeELM(bridge)
else:
    elm = ELM327(args.serial, bt_address=args.bt_address)
logger = CarLogger(elm, db, simulated=bool(args.simulate))
used_car = UsedCarCheck(logger)


def open_dashboard():
    url = f"http://{args.host}:{args.port}"
    # Web Bluetooth needs Chrome or Edge (Safari and Firefox don't have it)
    if shutil.which("open") and Path("/Applications/Google Chrome.app").exists():
        subprocess.run(["open", "-a", "Google Chrome", url])
        return
    for exe in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        if shutil.which(exe):
            subprocess.Popen([exe, url])
            return
    for path in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"):
        if Path(path).exists():
            subprocess.Popen([path, url])
            return
    webbrowser.open(url)


def snapshot() -> dict:
    snap = logger.snapshot()
    snap["transport"] = TRANSPORT
    snap["car_name"] = args.car_name
    snap["bridge"] = {"page_attached": bridge.ws is not None, "ble": bridge.ble, "device": bridge.device_name}
    return snap


@asynccontextmanager
async def lifespan(_app):
    logger.start()
    if not args.no_browser:
        threading.Timer(1.0, open_dashboard).start()
    yield
    logger.stop()


app = FastAPI(title="Car dashboard", lifespan=lifespan)


def need_car():
    if logger.status != "connected":
        raise HTTPException(503, f"Not connected to the car ({logger.status}). {logger.error or ''}".strip())


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/status")
def status():
    snap = snapshot()
    sup = set(snap["supported_pids"]) or None
    snap["sensors"] = sensor_meta(sup)
    snap["supported_pid_names"] = {f"{p:02X}": PID_NAMES.get(p, "Other") for p in snap["supported_pids"]}
    snap["db"] = str(db.path)
    return snap


@app.get("/api/history")
def history(seconds: float = 300):
    return logger.recent(seconds)


@app.get("/api/stream")
async def stream():
    async def gen():
        last = None
        while True:
            snap = snapshot()
            if snap["latest_ts"] != last or not snap["car_awake"]:
                last = snap["latest_ts"]
                yield f"data: {json.dumps(snap)}\n\n"
            await asyncio.sleep(0.5)
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.websocket("/ws/bridge")
async def ws_bridge(ws: WebSocket):
    """The dashboard page that holds the Bluetooth LE connection relays scanner traffic here."""
    await ws.accept()
    bridge.attach(ws, asyncio.get_running_loop())
    try:
        while True:
            bridge.on_message(await ws.receive_json())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bridge.detach(ws)


@app.get("/api/health")
def health():
    return logger.health()


@app.get("/api/dtc")
async def dtc(refresh: bool = False):
    if refresh or logger.dtc_cache is None:
        need_car()
        try:
            return await asyncio.to_thread(logger.read_dtcs)
        except AdapterLost as e:
            raise HTTPException(503, str(e))
    return logger.dtc_cache


@app.get("/api/dtc/history")
def dtc_history():
    return db.q("SELECT * FROM dtc_log ORDER BY ts DESC LIMIT 200")


@app.get("/api/usedcar")
def usedcar_state():
    """Progress of the used-car check, and the last finished report."""
    return used_car.view()


@app.post("/api/usedcar/start")
def usedcar_start():
    """Start the used-car check (about 1.5 minutes; asks you to start the engine if it's off)."""
    try:
        return used_car.start()
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/debug/raw")
async def debug_raw(cmd: str):
    """Send one read-only command to the scanner and return its raw reply (diagnostics)."""
    import re
    cmd = cmd.upper().replace(" ", "")
    if not re.fullmatch(r"01[0-9A-F]{2,12}[1-9]?|0902|AT(I|RV|DPN|DP)", cmd):
        raise HTTPException(400, "Only mode 01/09 reads and ATI/ATRV/ATDPN/ATDP are allowed.")
    need_car()
    t = __import__("time").time()
    def locked():
        with elm.lock:  # wait for the logger's current command, off the event loop
            return elm._raw(cmd, 5.0)
    raw = await asyncio.to_thread(locked)
    return {"cmd": cmd, "raw": raw, "ms": round((__import__("time").time() - t) * 1000)}


@app.get("/api/trips")
def trips(limit: int = 100):
    return db.trips(limit)


@app.get("/api/trips/{trip_id}")
def trip(trip_id: int, max_points: int = 1500):
    t = db.trip(trip_id, max_points)
    if t is None:
        raise HTTPException(404, "No such trip")
    return t


if __name__ == "__main__":
    mode = {"sim": "SIMULATED car", "ble": "scanner via Chrome Bluetooth (OBD BLE)",
            "serial": f"adapter at {args.serial}"}[TRANSPORT]
    print(f"\n  Car dashboard → http://{args.host}:{args.port}   ({mode}, data in {db.path})\n")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
