"""Used-car check: reads everything a buyer can learn from a car over standard OBD-II, then runs a
60-second idle test. Read-only: nothing here changes anything in the car.

What it can't see: accident history, rust, service records, gearbox, ABS, airbags, or (on most
cars) the odometer. The report says so, and the checklist in the dashboard covers those by hand.
"""
from __future__ import annotations

import statistics
import threading
import time
import traceback

from .elm import AdapterLost
from .sensors import (PID_DIST_CLEARED, PID_DIST_MIL, PID_MIN_CLEARED, PID_MIN_MIL, PID_STATUS,
                      PID_WARMUPS_CLEARED, BY_KEY)

IDLE_SECONDS = 60
WAIT_FOR_ENGINE_S = 120

# Self-tests ("readiness monitors") reported in PID 01. Bits per SAE J1979.
COMMON_TESTS = [(0, "Misfire"), (1, "Fuel system"), (2, "Engine components")]
PETROL_TESTS = {0: "Catalytic converter", 1: "Heated catalyst", 2: "Fuel vapour (EVAP) system",
                3: "Secondary air system", 4: "A/C refrigerant", 5: "Oxygen sensors",
                6: "Oxygen sensor heaters", 7: "EGR / VVT system"}
DIESEL_TESTS = {0: "NMHC catalyst", 1: "NOx / SCR system", 3: "Boost pressure system",
                5: "Exhaust gas sensor", 6: "Particulate filter (DPF)", 7: "EGR / VVT system"}

# Things standard OBD can't tell a buyer: listed in the report so nobody over-trusts it.
NOT_VISIBLE = ["accident or repair history", "rust and body condition", "service records",
               "gearbox, ABS and airbag modules", "the real odometer reading (on most cars)"]


def parse_readiness(d: bytes | None) -> dict | None:
    if not d or len(d) < 4:
        return None
    a, b, c, dd = d[:4]
    diesel = bool(b & 0x08)
    tests = [{"name": n, "complete": not (b & (1 << (bit + 4)))} for bit, n in COMMON_TESTS if b & (1 << bit)]
    table = DIESEL_TESTS if diesel else PETROL_TESTS
    tests += [{"name": n, "complete": not (dd & (1 << bit))} for bit, n in table.items() if c & (1 << bit)]
    return {"mil_on": bool(a & 0x80), "code_count": a & 0x7F, "diesel": diesel, "tests": tests}


class UsedCarCheck:
    def __init__(self, logger):
        self.lg = logger
        self.lock = threading.Lock()
        last = logger.db.get_meta("used_car_report")
        self.state = {"running": False, "step": None, "progress": 0, "error": None, "result": last}

    # ------------------------------------------------------------------ control
    def start(self) -> dict:
        with self.lock:
            if self.state["running"]:
                return self.view()
            if self.lg.status != "connected" or not self.lg.car_awake:
                raise RuntimeError("Connect the scanner and turn the ignition ON first.")
            self.state.update(running=True, step="Starting…", progress=0, error=None)
        threading.Thread(target=self._run, daemon=True, name="used-car-check").start()
        return self.view()

    def view(self) -> dict:
        return dict(self.state)

    def _step(self, text: str, progress: float):
        self.state.update(step=text, progress=round(progress))

    # ------------------------------------------------------------------ the check
    def _run(self):
        try:
            result = self._check()
            self.lg.db.set_meta("used_car_report", result)
            self.state.update(result=result, step="Done", progress=100)
        except AdapterLost as e:
            self.state["error"] = (f"The check stopped: lost the scanner ({e}). Check it's plugged in and connected, "
                                   "then run the check again." + (" The report below is from the last finished check."
                                                                   if self.state.get("result") else ""))
        except Exception as e:
            traceback.print_exc()
            self.state["error"] = f"{type(e).__name__}: {e}"
        finally:
            self.state["running"] = False

    def _retry(self, fn, *args):
        """Bluetooth scanners drop the odd reply. Wait for the link to come back and try again (3 tries)."""
        for attempt in range(3):
            try:
                return fn(*args)
            except AdapterLost:
                if attempt == 2:
                    raise
                self._step(self.state["step"].split(" (")[0] + " (scanner hiccup, retrying…)", self.state["progress"])
                end = time.time() + 20
                time.sleep(2)
                while time.time() < end and self.lg.status != "connected":
                    time.sleep(0.5)

    def _read(self, pid: int) -> bytes | None:
        if pid not in self.lg.supported:
            return None
        return self._retry(self.lg.elm.request, 1, pid)

    def _check(self) -> dict:
        lg, items = self.lg, []
        add = lambda id, title, status, value, detail: items.append(
            {"id": id, "title": title, "status": status, "value": value, "detail": detail})
        started = time.time()

        # 1. fault codes ------------------------------------------------------------
        self._step("Reading fault codes", 5)
        d = self._retry(lg.read_dtcs)
        codes = [{"kind": k, **c} for k in ("stored", "pending", "permanent") for c in d[k]]
        n_codes = f"{len(codes)} code" + ("" if len(codes) == 1 else "s")
        if d["mil_on"]:
            add("codes", "Fault codes", "serious", f"{n_codes}, light ON",
                "The check-engine light is ON. Get these codes diagnosed before you agree a price.")
        elif codes:
            add("codes", "Fault codes", "warning", f"{n_codes}, light off",
                "The check-engine light is off, but the engine computer has codes saved. Ask the seller "
                "about them and have a mechanic check what they mean for this car.")
        else:
            add("codes", "Fault codes", "good", "None", "No stored, pending or permanent fault codes.")

        # 2. check-engine light history --------------------------------------------------
        self._step("Reading check-engine light history", 12)
        km_mil = d.get("km_with_mil_on")
        mm = self._read(PID_MIN_MIL)
        min_mil = (mm[0] << 8 | mm[1]) if mm and len(mm) >= 2 else None
        if km_mil is not None or min_mil is not None:
            parts = [f"{km_mil} km" if km_mil is not None else None, f"{min_mil} min" if min_mil is not None else None]
            val = " · ".join(p for p in parts if p)
            bad = bool(km_mil) or bool(min_mil)
            add("mil_history", "Driven with the check-engine light on", "warning" if bad else "good", val,
                "The car reports it has been driven with the check-engine light on. Ask the seller why."
                if bad else "The car reports no driving with the check-engine light on.")

        # 3. self-tests (readiness) and the "codes cleared" counters ------------------------
        self._step("Reading the car's self-tests", 18)
        rd = parse_readiness(self._read(PID_STATUS))
        if rd and rd["tests"]:
            todo = [t["name"] for t in rd["tests"] if not t["complete"]]
            n = len(rd["tests"])
            explain = ("The car runs these self-tests on itself while driving. They reset to 'not complete' when "
                       "fault codes are cleared or the battery is disconnected, and finish again over a few days "
                       "of normal driving.")
            if not todo:
                add("readiness", "Self-tests", "good", f"{n} of {n} complete", "All the car's self-tests have finished. " + explain)
            else:
                add("readiness", "Self-tests", "warning" if len(todo) >= 3 else "info",
                    f"{n - len(todo)} of {n} complete",
                    f"Not complete: {', '.join(todo)}. " + explain +
                    (" Several are unfinished: ask the seller whether codes were cleared or the battery was "
                     "changed or disconnected recently." if len(todo) >= 3 else ""))
        else:
            add("readiness", "Self-tests", "unknown", None, "This car didn't report its self-test status.")

        dc, wu, tc = self._read(PID_DIST_CLEARED), self._read(PID_WARMUPS_CLEARED), self._read(PID_MIN_CLEARED)
        km_clr = (dc[0] << 8 | dc[1]) if dc and len(dc) >= 2 else None
        warm_clr = wu[0] if wu else None
        min_clr = (tc[0] << 8 | tc[1]) if tc and len(tc) >= 2 else None
        if km_clr is not None or warm_clr is not None or min_clr is not None:
            bits = [f"{km_clr:,} km" if km_clr is not None else None,
                    f"{warm_clr} warm-ups" if warm_clr is not None else None,
                    f"{min_clr:,} min of running" if min_clr is not None else None]
            recent = (km_clr is not None and km_clr < 300) or (km_clr is None and warm_clr is not None and warm_clr < 10)
            add("cleared", "Since codes were last cleared", "warning" if recent else "good",
                " · ".join(b for b in bits if b),
                ("Fault codes were cleared only recently. That's normal after a repair, but ask the seller what "
                 "was fixed and why. (On some cars this counter also resets after battery work.)") if recent else
                "The car has been driven a fair amount since codes were last cleared.")

        # 4. battery ------------------------------------------------------------------------
        self._step("Checking the battery", 25)
        rpm_now = lg.latest.get("rpm") or 0
        battery = None
        if rpm_now < 300:
            v = self._retry(lg.elm.voltage)
            if v is not None:
                st = "good" if v >= 12.4 else "warning" if v >= 12.0 else "serious"
                battery = ("battery", "Battery (engine off)", st, f"{v:.1f} V",
                           {"good": "Healthy resting voltage.",
                            "warning": "A little low: the battery may be weak or not fully charged.",
                            "serious": "Low: the battery may struggle to start the engine."}[st]
                           + " Measured at the OBD port, which can read slightly lower than at the battery. Most accurate "
                           "when the car has been off for a while: right after a drive it reads a little high.")
                add(*battery)
        else:
            add("battery", "Battery (engine off)", "unknown", None,
                "Not tested: the engine was already running. For a resting battery reading, switch the engine off "
                "(ignition still ON) and run the check again; it will ask you to start the engine afterwards.")

        # 5. idle test ----------------------------------------------------------------------
        self.started_in_check = rpm_now < 300
        if rpm_now < 300:
            self._step("Start the engine now (car parked, AC off, feet off the pedals)", 30)
            t_end = time.time() + WAIT_FOR_ENGINE_S
            while time.time() < t_end and (lg.latest.get("rpm") or 0) < 300:
                time.sleep(0.5)
        if (lg.latest.get("rpm") or 0) < 300:
            add("idle", "Idle test", "unknown", None,
                "The engine wasn't started, so the idle test didn't run. Run the check again and start the engine when asked.")
        else:
            self._step("Letting the idle settle", 35)
            time.sleep(8)
            t0 = time.time()
            while time.time() - t0 < IDLE_SECONDS:
                self._step(f"Idle test: {IDLE_SECONDS - int(time.time() - t0)} s left (don't touch the pedals)",
                           40 + 55 * (time.time() - t0) / IDLE_SECONDS)
                time.sleep(1)
            self._idle_items(lg.recent(IDLE_SECONDS + 25), t0, add, battery)

        # 6. what the car shares ---------------------------------------------------------------
        sup = lg.supported
        missing = [BY_KEY[k].name for k in ("fuel_level", "oil_temp") if BY_KEY[k].pid not in sup]
        info = lg.info or {}
        vin = info.get("vin") if info.get("vin_complete") else None
        return {
            "finished_at": time.time(), "took_s": round(time.time() - started),
            "simulated": lg.simulated, "vin": vin,
            "engine": "diesel" if (rd or {}).get("diesel", lg.diesel) else "petrol" if rd else None,
            "items": items, "codes": codes,
            "freeze_frame": d.get("freeze_frame"),
            "counts": {s: sum(1 for i in items if i["status"] == s) for s in ("good", "info", "warning", "serious", "unknown")},
            "supported_count": len(sup), "not_shared": missing, "not_visible": NOT_VISIBLE,
        }

    def _idle_items(self, hist, t0, add, battery):
        pts = [h for h in hist if h["ts"] >= t0]
        rpm = [h["rpm"] for h in pts if h.get("rpm") is not None]
        if len(rpm) < 10:
            add("idle", "Idle test", "unknown", None, "Not enough readings came through during the test. Try again.")
            return
        moved = any((h.get("speed") or 0) > 0 for h in pts)
        pressed = False
        for key in ("pedal", "throttle"):
            v = [h[key] for h in pts if h.get(key) is not None]
            if v and max(v) - min(v) > 6:
                pressed = True
        cool = [h["coolant"] for h in pts if h.get("coolant") is not None]
        lo, hi, avg = min(rpm), max(rpm), statistics.mean(rpm)
        rng = f"{lo:,.0f}–{hi:,.0f} rpm"
        if moved or pressed or lo < 300:
            add("idle", "Idle test", "unknown", rng,
                "The car moved, the accelerator was pressed or the engine stopped during the test. "
                "Run it again with the car parked and feet off the pedals.")
        elif cool and cool[-1] < 70:
            add("idle", "Idle test", "info", rng,
                f"The engine is still warming up ({cool[-1]:.0f} °C), and idle naturally drifts while it does. "
                "Repeat the check once it's above about 70 °C for a fair idle test.")
        elif hi - lo <= 150:
            add("idle", "Idle test", "good", rng, f"Warm idle stayed steady for {IDLE_SECONDS} s (average {avg:,.0f} rpm).")
        else:
            add("idle", "Idle test", "warning", rng,
                f"Warm idle moved by {hi - lo:,.0f} rpm in {IDLE_SECONDS} s. With the AC off, an unsteady idle can point "
                "to an air leak, a sensor or idle-control problem: point it out to the mechanic.")
        if cool:
            mx = max(cool)
            if mx > 105:
                add("temp", "Engine temperature", "serious", f"{mx:.0f} °C", "Overheating at idle: don't buy before a mechanic checks the cooling system.")
            else:
                add("temp", "Engine temperature", "good" if mx >= 70 else "info", f"{mx:.0f} °C",
                    "Normal operating temperature." if mx >= 70 else "Still warming up during the test.")
        # charging: from just after the engine started (the settle time before t0) to the end of the test
        running = [h for h in hist if (h.get("rpm") or 0) > 300 and h.get("voltage") is not None]
        volts = [h["voltage"] for h in running]
        if volts:
            v, peak = statistics.median(volts), max(volts)
            if 13.2 <= v <= 14.9:
                add("charging", "Charging (engine running)", "good", f"{v:.1f} V", "The alternator is charging the battery normally.")
            elif v > 14.9:
                add("charging", "Charging (engine running)", "warning", f"{v:.1f} V",
                    "Higher than the usual 13.2–14.9 V: ask a mechanic to check the charging system.")
            elif peak >= 13.5:
                add("charging", "Charging (engine running)", "info", f"{v:.1f} V (peak {peak:.1f} V)",
                    f"It reached {peak:.1f} V after the engine started, so the alternator does charge, then it settled at "
                    f"{v:.1f} V. Many newer cars lower the charging voltage once the battery is full ('smart' charging). "
                    "If you're unsure, ask the mechanic to test the battery and alternator.")
            elif self.started_in_check:
                add("charging", "Charging (engine running)", "warning", f"{v:.1f} V",
                    "Never reached the usual 13.2–14.9 V after the engine started. The battery may not be charging: "
                    "ask a mechanic to check the battery and alternator.")
            else:
                add("charging", "Charging (engine running)", "warning", f"{v:.1f} V",
                    "Below the usual 13.2–14.9 V. Many newer cars lower the charging voltage once the battery is full "
                    "('smart' charging), so this isn't proof of a fault. For a clearer reading, run the check starting "
                    "with the engine off; otherwise ask the mechanic to test the battery and alternator.")
