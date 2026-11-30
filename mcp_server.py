"""MCP server that lets Claude read your car: live sensors, fault codes, and recorded trips.

Live data comes from the dashboard server (which owns the Bluetooth adapter), so start it first
with ./run.sh. Trip history is read straight from the SQLite file, read-only.
Claude can't clear fault codes or change anything in the car: every tool here only reads.
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

from mcp.server.mcpserver import MCPServer

ROOT = Path(__file__).parent
DASHBOARD = os.environ.get("CAR_DASHBOARD_URL", "http://127.0.0.1:8000")
DB_PATH = Path(os.environ.get("CAR_DB", ROOT / "data" / "car.db"))

mcp = MCPServer(
    "car",
    instructions=(
        "Tools for a car read through an ELM327 OBD-II scanner: the user's own car, or a used car they are "
        "thinking of buying. Live tools need the dashboard server running (./run.sh in the project folder). "
        "Trip history is in SQLite; use query_database for custom analysis. If a result says "
        "'simulated': true, the numbers come from a fake car, not a real one. These tools only read; nothing "
        "can clear codes or change the car. Explain findings in plain language. Fault codes are clues, not "
        "verdicts: say clearly what needs a mechanic, and never tell the user a car is safe to buy from OBD "
        "data alone (it can't see accidents, rust, service history, gearbox, ABS or airbags)."
    ),
)


def _get(path: str):
    try:
        with urllib.request.urlopen(DASHBOARD + path, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"dashboard_error": json.load(e).get("detail", str(e))}
    except (urllib.error.URLError, OSError):
        return {"dashboard_error": f"The car dashboard isn't running at {DASHBOARD}. Start it with ./run.sh in "
                         f"{ROOT} (car ignition ON, scanner plugged in)."}


def _db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"No data yet: {DB_PATH} doesn't exist. Run the dashboard and drive first.")
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _iso(ts):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else None


def _trip_row(r: dict) -> dict:
    end = r["end_ts"]
    secs = (end or time.time()) - r["start_ts"]
    return {
        "id": r["id"], "start": _iso(r["start_ts"]), "end": _iso(end), "in_progress": end is None,
        "duration_min": round(secs / 60, 1), "distance_km": round(r["distance_km"] or 0, 2),
        "avg_moving_speed_kmh": round(r["distance_km"] / (r["moving_s"] / 3600), 1) if r["moving_s"] else None,
        "max_speed_kmh": r["max_speed"], "max_rpm": r["max_rpm"], "idle_percent": round(100 * (r["idle_s"] or 0) / secs, 1) if secs else None,
        "max_boost_bar": r["max_boost"], "max_rail_bar": r["max_rail"],
        "coolant_start_c": r["start_coolant"], "coolant_max_c": r["max_coolant"], "samples": r["samples"],
    }


@mcp.tool()
def get_live_data() -> dict:
    """Current readings from the car right now (speed, rpm, boost, temperatures, rail pressure,
    battery voltage...), connection status, the trip in progress, and vehicle info (VIN, protocol)."""
    s = _get("/api/status")
    if "dashboard_error" in s:
        return s
    units = {x["key"]: x["unit"] for x in s.get("sensors", [])}
    return {
        "simulated": s["simulated"], "connection": s["status"], "car_awake": s["car_awake"], "error": s["error"],
        "reading_age_s": round(time.time() - s["latest_ts"], 1) if s.get("latest_ts") else None,
        "readings": {k: {"value": round(v, 2), "unit": units.get(k, "kPa" if k == "map_kpa" else "")}
                     for k, v in (s.get("latest") or {}).items() if v is not None},
        "trip_in_progress": s.get("trip"), "vehicle": s.get("info"),
        "check_engine_light_on": s.get("mil_on"), "stored_code_count": s.get("dtc_count"),
        "outside_air_pressure_kpa": s.get("baro_kpa"),
    }


@mcp.tool()
def get_recent_history(seconds: int = 300) -> dict:
    """Min / average / max / latest of every sensor over the last `seconds` (max 900) of live data,
    plus a downsampled time series (~60 points). Good for 'how is the engine behaving right now?'."""
    h = _get(f"/api/history?seconds={min(int(seconds), 900)}")
    if isinstance(h, dict):
        return h
    if not h:
        return {"note": "No live samples in that window (car off, or dashboard just started)."}
    keys = [k for k in h[-1] if k != "ts"]
    stats = {}
    for k in keys:
        vals = [p[k] for p in h if p.get(k) is not None]
        if vals:
            stats[k] = {"min": round(min(vals), 2), "avg": round(statistics.mean(vals), 2),
                        "max": round(max(vals), 2), "latest": round(vals[-1], 2)}
    step = max(1, len(h) // 60)
    series = [{"t": _iso(p["ts"]), **{k: round(p[k], 2) for k in keys if p.get(k) is not None}} for p in h[::step]]
    return {"samples": len(h), "from": _iso(h[0]["ts"]), "to": _iso(h[-1]["ts"]), "stats": stats, "series": series}


@mcp.tool()
def read_fault_codes(refresh: bool = True) -> dict:
    """Read diagnostic trouble codes from the engine computer: stored, pending, and permanent codes,
    check-engine light state, km driven with the light on, and the freeze frame (sensor snapshot
    when the fault was recorded). refresh=True asks the car now; False returns the last reading."""
    return _get("/api/dtc" + ("?refresh=true" if refresh else ""))


@mcp.tool()
def used_car_check(run: bool = False) -> dict:
    """The used-car check report: fault codes, check-engine light history, the car's self-tests and
    'since codes were cleared' counters, battery, a 60-second idle test, and what the car doesn't share.
    run=False returns the last finished report. run=True starts a new check (about 1.5 minutes; if the
    engine is off, the user must start it when the dashboard asks) and waits for it to finish."""
    if not run:
        return _get("/api/usedcar")
    try:
        req = urllib.request.Request(DASHBOARD + "/api/usedcar/start", method="POST")
        urllib.request.urlopen(req, timeout=30).read()
    except urllib.error.HTTPError as e:
        return {"dashboard_error": json.load(e).get("detail", str(e))}
    except (urllib.error.URLError, OSError):
        return _get("/api/usedcar")
    end = time.time() + 240
    while time.time() < end:
        st = _get("/api/usedcar")
        if "dashboard_error" in st or not st.get("running"):
            return st
        time.sleep(3)
    return {**_get("/api/usedcar"), "note": "Still running; call again with run=False in a minute."}


@mcp.tool()
def get_health_checks() -> list | dict:
    """Rule-of-thumb health checks from live data: battery/charging, check-engine light, air-flow and
    intake-air sensors, fuel mixture, engine warm-up, EGR valve tracking (only what the car supports)."""
    return _get("/api/health")


@mcp.tool()
def sensor_guide() -> list | dict:
    """What each sensor on this car means, its unit, and typical healthy ranges for this engine.
    Also lists which OBD PIDs the car supports."""
    s = _get("/api/status")
    if "dashboard_error" in s:
        from obdcar.sensors import sensor_meta
        return sensor_meta()
    return {"sensors": s["sensors"], "supported_pids": s["supported_pid_names"]}


@mcp.tool()
def list_trips(limit: int = 20) -> list[dict]:
    """Recorded drives, newest first: duration, distance, speeds, idling %, max boost/rpm, coolant warm-up."""
    with _db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM trips ORDER BY start_ts DESC LIMIT ?", (limit,))]
    return [_trip_row(r) for r in rows]


@mcp.tool()
def get_trip(trip_id: int, max_points: int = 120) -> dict:
    """One trip's summary, per-sensor min/avg/max, and its time series downsampled to `max_points`."""
    with _db() as c:
        t = c.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not t:
            return {"error": f"No trip {trip_id}"}
        rows = [dict(r) for r in c.execute("SELECT * FROM samples WHERE trip_id = ? ORDER BY ts", (trip_id,))]
    cols = [k for k in (rows[0] if rows else {}) if k not in ("trip_id", "ts")]
    stats = {}
    for k in cols:
        vals = [r[k] for r in rows if r[k] is not None]
        if vals:
            stats[k] = {"min": round(min(vals), 2), "avg": round(statistics.mean(vals), 2), "max": round(max(vals), 2)}
    step = max(1, len(rows) // max(10, max_points))
    t0 = rows[0]["ts"] if rows else 0
    series = [{"min": round((r["ts"] - t0) / 60, 2), **{k: round(r[k], 2) for k in cols if r[k] is not None}} for r in rows[::step]]
    return {"trip": _trip_row(dict(t)), "sensor_stats": stats, "series": series}


@mcp.tool()
def query_database(sql: str) -> dict:
    """Run a read-only SQL SELECT on the car's history (SQLite). Returns up to 500 rows.

    Tables:
      trips(id, start_ts, end_ts, distance_km, moving_s, idle_s, max_speed, max_rpm, max_boost,
            max_rail, start_coolant, max_coolant, samples)
      samples(trip_id, ts, rpm, speed [km/h], load [%], throttle [%], pedal [%], pedal2, map_kpa [absolute],
              boost [bar above outside air], maf [g/s], rail [bar], coolant [°C], iat [°C], oil_temp [°C],
              fuel_level [%], stft [%], ltft [%], egr_cmd [%], egr_err [%], voltage [V])
              -- about one row per second while the engine runs; NULL when the car doesn't report it
      dtc_log(ts, kind ['stored'|'pending'|'permanent'|'cleared'], code, description)
      meta(key, value JSON)  -- vehicle info, supported_pids, baro_kpa, diesel, used_car_report
    Timestamps are unix seconds; use datetime(ts, 'unixepoch', 'localtime') for readable times.
    """
    if not sql.lstrip().lower().startswith(("select", "with")):
        return {"error": "Only SELECT / WITH queries are allowed."}
    with _db() as c:
        c.execute("PRAGMA query_only = ON")
        cur = c.execute(sql)
        rows = cur.fetchmany(501)
        cols = [d[0] for d in cur.description or []]
    return {"columns": cols, "rows": [list(r) for r in rows[:500]], "truncated": len(rows) > 500}


if __name__ == "__main__":
    mcp.run()
