"""SQLite storage: trips, per-second samples, fault-code history, and vehicle info."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SAMPLE_COLS = ["rpm", "speed", "load", "throttle", "pedal", "pedal2", "map_kpa", "boost", "maf", "rail",
               "coolant", "iat", "oil_temp", "fuel_level", "stft", "ltft", "egr_cmd", "egr_err", "voltage"]

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY,
    start_ts REAL NOT NULL,          -- unix seconds
    end_ts REAL,                     -- NULL while the trip is in progress
    distance_km REAL DEFAULT 0,
    moving_s REAL DEFAULT 0,         -- seconds with speed > 0
    idle_s REAL DEFAULT 0,           -- seconds with engine running and speed = 0
    max_speed REAL, max_rpm REAL, max_boost REAL, max_rail REAL,
    start_coolant REAL, max_coolant REAL,
    samples INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS samples (
    trip_id INTEGER REFERENCES trips(id),
    ts REAL NOT NULL,
    {", ".join(c + " REAL" for c in SAMPLE_COLS)}
);
CREATE INDEX IF NOT EXISTS samples_trip ON samples(trip_id, ts);
CREATE TABLE IF NOT EXISTS dtc_log (
    ts REAL NOT NULL,
    kind TEXT NOT NULL,              -- stored | pending | permanent | cleared
    code TEXT,
    description TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        # Close trips left open by a crash / quit
        self.conn.execute(
            "UPDATE trips SET end_ts = (SELECT MAX(ts) FROM samples WHERE trip_id = trips.id) WHERE end_ts IS NULL")
        self.conn.execute("UPDATE trips SET end_ts = start_ts WHERE end_ts IS NULL")
        self.conn.commit()

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def x(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    # ---- meta ---
    def set_meta(self, key: str, value) -> None:
        self.x("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, json.dumps(value)))

    def get_meta(self, key: str, default=None):
        rows = self.q("SELECT value FROM meta WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    # ---- trips / samples ---
    def start_trip(self, ts: float, coolant) -> int:
        return self.x("INSERT INTO trips(start_ts, start_coolant) VALUES (?, ?)", (ts, coolant))

    def update_trip(self, trip_id: int, stats: dict, end_ts: float | None = None) -> None:
        cols = ["distance_km", "moving_s", "idle_s", "max_speed", "max_rpm", "max_boost", "max_rail",
                "max_coolant", "samples"]
        sets = ", ".join(f"{c} = ?" for c in cols)
        self.x(f"UPDATE trips SET {sets}, end_ts = ? WHERE id = ?",
               [stats.get(c) for c in cols] + [end_ts, trip_id])

    def add_sample(self, trip_id: int, ts: float, s: dict) -> None:
        cols = ["trip_id", "ts"] + SAMPLE_COLS
        self.x(f"INSERT INTO samples({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
               [trip_id, ts] + [s.get(c) for c in SAMPLE_COLS])

    def trips(self, limit: int = 100) -> list[dict]:
        return self.q("SELECT * FROM trips ORDER BY start_ts DESC LIMIT ?", (limit,))

    def trip(self, trip_id: int, max_points: int = 1500) -> dict | None:
        rows = self.q("SELECT * FROM trips WHERE id = ?", (trip_id,))
        if not rows:
            return None
        samples = self.q("SELECT * FROM samples WHERE trip_id = ? ORDER BY ts", (trip_id,))
        step = max(1, len(samples) // max_points)
        return {"trip": rows[0], "samples": samples[::step], "total_samples": len(samples)}

    def log_dtcs(self, kind: str, codes: list[tuple[str, str]]) -> None:
        """Record codes only when the set changes, so the log is a history of changes."""
        last = self.q("SELECT code FROM dtc_log WHERE kind = ? AND ts = (SELECT MAX(ts) FROM dtc_log WHERE kind = ?)",
                      (kind, kind))
        if sorted(r["code"] or "" for r in last) == sorted(c for c, _ in codes) or (not last and not codes):
            return
        now = time.time()
        with self.lock:
            if codes:
                self.conn.executemany("INSERT INTO dtc_log VALUES (?, ?, ?, ?)", [(now, kind, c, d) for c, d in codes])
            else:
                self.conn.execute("INSERT INTO dtc_log VALUES (?, ?, NULL, 'none')", (now, kind))
            self.conn.commit()
