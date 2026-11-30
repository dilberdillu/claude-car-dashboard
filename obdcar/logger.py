"""Background thread that owns the adapter: polls sensors, records trips, reads fault codes."""
from __future__ import annotations

import statistics
import threading
import time
import traceback
from collections import deque

from .db import DB
from .dtc import decode_code, describe, parse_dtc_reply
from .elm import ELM327, AdapterLost
from .sensors import PID_BARO, PID_DIST_MIL, PID_STATUS, SENSORS

SEA_LEVEL_KPA = 101.3
TRIP_END_AFTER_S = 30          # engine off this long -> trip over
MIN_TRIP_SAMPLES = 10          # shorter "trips" (e.g. a quick start/stop) are discarded


class CarLogger(threading.Thread):
    def __init__(self, elm: ELM327, db: DB, simulated: bool = False):
        super().__init__(daemon=True, name="car-logger")
        self.elm, self.db, self.simulated = elm, db, simulated
        self.stop_evt = threading.Event()
        self.state_lock = threading.Lock()
        self.status = "starting"
        self.error: str | None = None
        self.car_awake = False
        self.latest: dict = {}
        self.latest_ts: float | None = None
        self.slow_vals: dict = {}
        self.history: deque = deque(maxlen=900)     # ~15 minutes for the live charts
        self.supported: set[int] = set(db.get_meta("supported_pids", []) or [])
        self.info: dict = db.get_meta("vehicle", {}) or {}
        self.baro: float | None = db.get_meta("baro_kpa")      # measured with engine off
        self.baro_est: float | None = None                      # estimated from warm idle until then
        self.trip_id: int | None = None
        self.trip: dict = {}
        self.engine_off_since: float | None = None
        self.dtc_cache: dict | None = None
        self.last_dtc_count: int | None = None
        self.cycle = 0
        self.multi_ok: bool | None = None      # does the car answer several PIDs per request?
        self.multi_empty = 0
        self.diesel: bool | None = db.get_meta("diesel")   # from the car's own status reply (PID 01)

    # ---------------------------------------------------------------- lifecycle
    def stop(self):
        self.stop_evt.set()

    def run(self):
        while not self.stop_evt.is_set():
            try:
                self.status, self.error = "connecting", None
                self.elm.connect()
                self._on_connect()
                self.status = "connected"
                while not self.stop_evt.is_set():
                    self._poll_once()
            except AdapterLost as e:
                self.error = str(e)
            except Exception as e:  # keep running whatever happens
                self.error = f"{type(e).__name__}: {e}"
                traceback.print_exc()
            self._end_trip()
            self.status, self.car_awake = "disconnected", False
            if not self.elm.answered:
                self.elm.close()  # never answered: reopen next time, which retries the Bluetooth link
            self.stop_evt.wait(5 if self.elm.answered else 1)

    def _on_connect(self):
        self.supported = self.elm.supported_pids()
        self.db.set_meta("supported_pids", sorted(self.supported))
        self.info.update({
            "adapter": self.elm.adapter_version,
            "protocol": self.elm.protocol,
            "protocol_name": "ISO 15765-4 CAN (29-bit, 500 kbaud)" if (self.elm.protocol or "").endswith("7")
            else f"ELM protocol {self.elm.protocol}",
        })
        try:
            vin = self.elm.vin()
            if vin:
                self.info["vin"] = vin
                self.info["vin_complete"] = len(vin) == 17
        except AdapterLost:
            raise
        except Exception:
            pass
        self.db.set_meta("vehicle", self.info)
        if PID_BARO in self.supported:
            d = self.elm.request(1, PID_BARO)
            if d and 60 < d[0] < 110:
                self.baro = float(d[0])
                self.db.set_meta("baro_kpa", self.baro)
        self.read_dtcs()

    # ---------------------------------------------------------------- polling
    def _read(self, sensor) -> float | None:
        if sensor.pid is None:
            return self.elm.voltage()
        if sensor.pid not in self.supported:
            return None
        data = self.elm.request(1, sensor.pid)
        if not data or len(data) < sensor.nbytes:
            return None
        return float(sensor.decode(data))

    def _read_batch(self, sensors) -> dict:
        """Read several sensors, 6 per request when the car supports it (much faster over Bluetooth LE)."""
        sensors = [s for s in sensors if s.pid in self.supported]
        out: dict = {}
        if self.multi_ok is not False and self.elm.is_can:
            got_any = False
            for group in self._groups(sensors):
                got = self.elm.request_multi([s.pid for s in group], {s.pid: s.nbytes for s in group})
                if got:
                    got_any = True
                    if self.multi_ok is None:
                        self.multi_ok = len(got) == len(group) or len(got) >= 2
                        if not self.multi_ok:
                            break
                for s in group:
                    d = got.get(s.pid)
                    if d is not None and len(d) >= s.nbytes:
                        out[s.key] = float(s.decode(d))
            if self.multi_ok and got_any:
                return out
            # Nothing came back for a multi-reading request: some cars (e.g. with the engine off, ignition ON)
            # only answer one reading at a time, so ask one by one this cycle.
            if not got_any and self.multi_ok is None:
                self.multi_empty += 1
                if self.multi_empty >= 3:
                    self.multi_ok = False
        for s in sensors:
            out[s.key] = self._read(s)
        return out

    @staticmethod
    def _groups(sensors):
        """Pack PIDs so each reply fits one CAN frame: 6 data bytes after the 0x41 (each PID = 1 + its bytes).
        This scanner drops the rest of multi-frame replies, so bigger batches come back cut off."""
        groups, cur, used = [], [], 0
        for s in sensors:
            need = 1 + s.nbytes
            if cur and used + need > 6:
                groups.append(cur)
                cur, used = [], 0
            cur.append(s)
            used += need
        if cur:
            groups.append(cur)
        return groups

    def _poll_once(self):
        t = time.time()
        slow = self.cycle % 5 == 0
        self.cycle += 1
        vals: dict = {}
        due = [s for s in SENSORS if s.fast or slow]
        raw = self._read_batch([s for s in due if s.pid is not None])
        for s in due:
            v = self.elm.voltage() if s.pid is None else raw.get(s.key)
            if s.key == "boost":
                vals["map_kpa"] = v
                if v is not None:
                    rpm = vals.get("rpm")
                    if rpm is not None and rpm < 50 and 60 < v < 110 and (self.baro is None or abs(v - self.baro) >= 1):
                        self.baro = v  # engine off: manifold pressure == outside air pressure
                        self.db.set_meta("baro_kpa", v)
                    elif (self.baro is None and self.diesel and rpm is not None and 600 < rpm < 1000
                          and not vals.get("speed") and 80 < v < 106):
                        # A diesel has no throttle, so at idle the manifold sits at about outside pressure.
                        self.baro_est = v if self.baro_est is None else min(self.baro_est, v)
                    v = round((v - (self.baro or self.baro_est or SEA_LEVEL_KPA)) / 100, 2) + 0.0
            if s.fast:
                vals[s.key] = v
            else:
                self.slow_vals[s.key] = v
        sample = {**self.slow_vals, **vals}
        awake = any(sample.get(k) is not None for k in ("rpm", "speed", "load"))
        with self.state_lock:
            self.car_awake = awake
            if awake:
                self.latest, self.latest_ts = sample, t
                self.history.append({"ts": t, **sample})
        if awake:
            self._update_trip(t, sample)
        elif self.trip_id is not None:
            self.engine_off_since = self.engine_off_since or t
            if t - self.engine_off_since > TRIP_END_AFTER_S:
                self._end_trip()

        if self.cycle % 30 == 0 and awake:
            self._check_mil()
        if not awake:
            self.stop_evt.wait(2)  # ignition off: the adapter answers but the car is asleep

    def _check_mil(self):
        d = self.elm.request(1, PID_STATUS)
        if d:
            count = d[0] & 0x7F
            if self.last_dtc_count is not None and count != self.last_dtc_count:
                self.read_dtcs()
            self.last_dtc_count = count

    # ---------------------------------------------------------------- trips
    def _update_trip(self, t: float, s: dict):
        rpm, speed = s.get("rpm") or 0, s.get("speed") or 0
        engine_on = rpm > 300
        if engine_on:
            self.engine_off_since = None
            if self.trip_id is None:
                self.trip_id = self.db.start_trip(t, s.get("coolant"))
                self.trip = {"start_ts": t, "last_ts": t, "distance_km": 0.0, "moving_s": 0.0, "idle_s": 0.0,
                             "samples": 0}
        elif self.trip_id is not None:
            if self.engine_off_since is None:
                self.engine_off_since = t
            elif t - self.engine_off_since > TRIP_END_AFTER_S:
                self._end_trip()
                return
        if self.trip_id is None:
            return
        tr = self.trip
        dt = min(5.0, t - tr["last_ts"])
        tr["last_ts"] = t
        tr["distance_km"] += speed * dt / 3600
        if speed > 0:
            tr["moving_s"] += dt
        elif engine_on:
            tr["idle_s"] += dt
        for key, col in (("speed", "max_speed"), ("rpm", "max_rpm"), ("boost", "max_boost"),
                         ("rail", "max_rail"), ("coolant", "max_coolant")):
            v = s.get(key)
            if v is not None:
                tr[col] = max(tr.get(col) if tr.get(col) is not None else v, v)
        tr["samples"] += 1
        self.db.add_sample(self.trip_id, t, s)
        if tr["samples"] % 15 == 0:
            self.db.update_trip(self.trip_id, tr)

    def _end_trip(self):
        if self.trip_id is None:
            return
        if self.trip.get("samples", 0) < MIN_TRIP_SAMPLES:
            self.db.x("DELETE FROM samples WHERE trip_id = ?", (self.trip_id,))
            self.db.x("DELETE FROM trips WHERE id = ?", (self.trip_id,))
        else:
            self.db.update_trip(self.trip_id, self.trip, end_ts=self.trip["last_ts"])
        self.trip_id, self.trip, self.engine_off_since = None, {}, None

    # ---------------------------------------------------------------- fault codes
    def read_dtcs(self) -> dict:
        elm = self.elm
        with elm.lock:
            status = elm.request(1, PID_STATUS)
            mil = bool(status and status[0] & 0x80)
            count = status[0] & 0x7F if status else None
            diesel = bool(status and len(status) > 1 and status[1] & 0x08)
            kinds = {}
            for kind, mode in (("stored", 0x03), ("pending", 0x07), ("permanent", 0x0A)):
                kinds[kind] = parse_dtc_reply(elm.query(f"{mode:02X}"), mode, elm.is_can)
            ff_code, freeze = None, {}
            d = elm.request(2, 2, "00")
            if d and len(d) >= 2 and d[:2] != b"\x00\x00":
                ff_code = decode_code(d[:2].hex().upper())
                for s in SENSORS:
                    if s.pid is None or s.pid not in self.supported or s.hidden:
                        continue
                    try:
                        fd = elm.request(2, s.pid, "00")
                    except AdapterLost:
                        fd = None   # a freeze-frame value is nice to have; don't lose the codes over one slow reply
                    if fd and len(fd) >= s.nbytes:
                        v = float(s.decode(fd))
                        if s.key == "boost":
                            v = round((v - (self.baro or self.baro_est or SEA_LEVEL_KPA)) / 100, 2) + 0.0
                        freeze[s.key] = round(v, 2)
            dist_mil = None
            if PID_DIST_MIL in self.supported:
                dd = elm.request(1, PID_DIST_MIL)
                dist_mil = (dd[0] << 8 | dd[1]) if dd and len(dd) >= 2 else None
        result = {
            "read_at": time.time(), "mil_on": mil, "reported_count": count, "diesel": diesel,
            "km_with_mil_on": dist_mil,
            **{k: [{"code": c, "description": describe(c)} for c in v] for k, v in kinds.items()},
            "freeze_frame": {"triggered_by": ff_code, "description": describe(ff_code) if ff_code else None,
                             "values": freeze} if ff_code else None,
        }
        if status and len(status) > 1:
            self.diesel = diesel
            self.db.set_meta("diesel", diesel)
        for kind, codes in kinds.items():
            self.db.log_dtcs(kind, [(c, describe(c)) for c in codes])
        self.last_dtc_count = count
        self.dtc_cache = result
        return result

    # ---------------------------------------------------------------- views
    def snapshot(self) -> dict:
        with self.state_lock:
            trip = None
            if self.trip_id is not None:
                trip = {"id": self.trip_id, **{k: v for k, v in self.trip.items()}}
            return {
                "simulated": self.simulated, "status": self.status, "error": self.error,
                "car_awake": self.car_awake, "latest": dict(self.latest), "latest_ts": self.latest_ts,
                "trip": trip, "info": self.info, "supported_pids": sorted(self.supported),
                "baro_kpa": self.baro, "baro_est_kpa": self.baro_est, "multi_pid": self.multi_ok, "diesel": self.diesel,
                "mil_on": self.dtc_cache["mil_on"] if self.dtc_cache else None,
                "dtc_count": self.last_dtc_count,
            }

    def recent(self, seconds: float = 300) -> list[dict]:
        cutoff = time.time() - seconds
        with self.state_lock:
            return [h for h in self.history if h["ts"] >= cutoff]

    def health(self) -> list[dict]:
        snap = self.snapshot()
        s = snap["latest"]
        hist = self.recent(900)
        out = []

        def add(name, status, value, detail):
            out.append({"check": name, "status": status, "value": value, "detail": detail})

        v, rpm = s.get("voltage"), s.get("rpm") or 0
        if v is None:
            add("Battery & charging", "unknown", None, "No voltage reading yet.")
        elif rpm > 300:
            run_v = [h["voltage"] for h in hist if h.get("voltage") is not None and (h.get("rpm") or 0) > 300]
            lo_v, hi_v = (min(run_v), max(run_v)) if run_v else (v, v)
            if 13.2 <= v <= 14.9:
                add("Battery & charging", "good", f"{v:.1f} V", "Alternator is charging normally.")
            elif v < 13.2 and hi_v >= 13.5:
                add("Battery & charging", "info", f"{v:.1f} V", f"Charging voltage has moved between {lo_v:.1f} and {hi_v:.1f} V "
                    "with the engine running. Many newer cars lower it once the battery is full ('smart' charging).")
            else:
                add("Battery & charging", "warning", f"{v:.1f} V",
                    "Outside the normal 13.2–14.9 V while running: get the alternator/battery checked.")
        else:
            st = "good" if v >= 12.4 else "warning" if v >= 12.0 else "serious"
            add("Battery & charging", st, f"{v:.1f} V",
                {"good": "Healthy resting voltage.", "warning": "A little low: battery may be weak or not fully charged.",
                 "serious": "Low: the battery may struggle to start the engine."}[st])

        d = self.dtc_cache
        if d is None:
            add("Check-engine light", "unknown", None, "Fault codes not read yet.")
        else:
            n = len(d["stored"]) + len(d["pending"]) + len(d["permanent"])
            kinds = ", ".join(f"{len(d[k])} {k}" for k in ("stored", "pending", "permanent") if d[k])
            if d["mil_on"]:
                add("Check-engine light", "serious", "ON", f"Light is ON with {kinds} code{'s' if n > 1 else ''}. See Fault codes.")
            elif n:
                add("Check-engine light", "warning", "off", f"Light is off, but the car has {kinds} code{'s' if n > 1 else ''} saved. See Fault codes.")
            else:
                add("Check-engine light", "good", "off", "No fault codes.")

        if 0x10 in self.supported:
            idle = [h["maf"] for h in hist if h.get("maf") is not None and 550 <= (h.get("rpm") or 0) <= 1100
                    and not h.get("speed")]
            if not idle:
                add("Air-flow (MAF) sensor", "unknown", None, "Needs some idling data (engine running, car stopped).")
            else:
                m = statistics.median(idle)
                add("Air-flow (MAF) sensor", "serious" if m < 0.8 else "good", f"{m:.1f} g/s at idle",
                    "Reading is near zero with the engine running: the sensor or its wiring has a problem "
                    "(codes P0100–P0103 usually go with this)." if m < 0.8
                    else "Sensor is reporting air flow at idle.")

        iat = s.get("iat")
        if 0x0F in self.supported:
            if iat is None:
                add("Intake air temp sensor", "unknown", None, "No reading yet.")
            else:
                bad = iat <= -39
                add("Intake air temp sensor", "serious" if bad else "good", f"{iat:.0f} °C",
                    "Reads -40 °C: sensor unplugged or open circuit (code P0113 usually goes with this)." if bad
                    else "Reading looks plausible.")

        lt = [h["ltft"] for h in hist if h.get("ltft") is not None and (h.get("rpm") or 0) > 500]
        if lt:
            m = statistics.median(lt)
            st = "good" if abs(m) <= 10 else "warning" if abs(m) <= 20 else "serious"
            add("Fuel mixture (long-term trim)", st, f"{m:+.0f}%",
                {"good": "The engine computer isn't having to correct the fuel mix much.",
                 "warning": "The computer is correcting the fuel mix more than usual. Worth a mechanic's look.",
                 "serious": "Large fuel-mix correction: often an air leak, fuel supply or sensor problem."}[st]
                + (" (Running lean.)" if m > 10 else " (Running rich.)" if m < -10 else ""))

        c = s.get("coolant")
        trip = snap["trip"]
        if c is None:
            add("Engine temperature", "unknown", None, "No reading yet.")
        elif c > 105:
            add("Engine temperature", "critical", f"{c:.0f} °C", "Overheating: stop safely and check coolant.")
        elif c >= 75:
            add("Engine temperature", "good", f"{c:.0f} °C", "At normal operating temperature.")
        elif trip and trip["last_ts"] - trip["start_ts"] > 15 * 60 and trip.get("moving_s", 0) > 600:
            add("Engine temperature", "warning", f"{c:.0f} °C",
                "Still below 75 °C after 15+ minutes of driving: the thermostat may be stuck open.")
        else:
            add("Engine temperature", "info", f"{c:.0f} °C", "Warming up. Go easy on the engine until ~70 °C.")

        egr = [abs(h["egr_err"]) for h in hist if (h.get("egr_cmd") or 0) > 10 and h.get("egr_err") is not None]
        if 0x2D not in self.supported:
            pass
        elif len(egr) < 5:
            add("EGR valve", "unknown", None, "Needs a few minutes of driving data.")
        else:
            m = statistics.mean(egr)
            add("EGR valve", "warning" if m > 25 else "good", f"avg error {m:.0f}%",
                "Valve isn't tracking its commands well; a sticking or clogged valve is common on diesels." if m > 25
                else "Valve follows its commands.")
        return out
