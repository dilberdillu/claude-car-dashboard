"""Sensor (PID) definitions, decoders, and plain-language explanations.

These are standard OBD-II (SAE J1979) mode-01 readings. Every car supports a different subset;
the dashboard asks the car which ones it has and only shows those. Ranges in `typical` are rules
of thumb for a warm, healthy engine, not specifications for any particular car.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


def u16(d: bytes) -> int:
    return (d[0] << 8) | d[1]


@dataclass
class Sensor:
    key: str
    pid: int | None            # mode-01 PID, or None for non-PID values (battery voltage)
    name: str
    unit: str
    decode: Callable[[bytes], float] | None
    fast: bool                 # polled every cycle (True) or every few cycles (False)
    lo: float                  # default chart range
    hi: float
    typical: str
    learn: str
    nbytes: int = 1
    hidden: bool = False       # stored but not given its own dashboard tile
    extra: dict = field(default_factory=dict)


SENSORS: list[Sensor] = [
    Sensor("speed", 0x0D, "Vehicle speed", "km/h", lambda d: d[0], True, 0, 140,
           "Matches the road; your speedometer usually reads a few % higher.",
           "Speed as the engine computer sees it, from the wheel/gearbox speed sensor. Car "
           "speedometers are built to read slightly high, so this number is often a bit lower "
           "than the dial (and closer to GPS)."),
    Sensor("rpm", 0x0C, "Engine speed", "rpm", lambda d: u16(d) / 4, True, 0, 6000,
           "Warm idle is usually ~650–900 rpm; a little higher while the engine is cold.",
           "How fast the crankshaft turns. Idle should settle and stay steady once the engine is warm. "
           "An idle that keeps rising and falling (\"hunting\") or is very rough is worth showing a mechanic.",
           nbytes=2),
    Sensor("load", 0x04, "Engine load", "%", lambda d: d[0] * 100 / 255, True, 0, 100,
           "Low at idle and steady cruise, high when climbing or overtaking.",
           "The engine computer's estimate of how much of the engine's available effort is "
           "being used right now. High load at low rpm (\"lugging\") is harder on the engine "
           "than the same load at a sensible rpm; drop a gear on steep climbs."),
    Sensor("throttle", 0x11, "Throttle position", "%", lambda d: d[0] * 100 / 255, True, 0, 100,
           "Raw sensor value: a few % (often 10–20%) when closed, much higher when you press the pedal.",
           "How far the throttle valve is open (mostly petrol engines). The car reports the raw sensor "
           "reading, so closed is rarely exactly 0%."),
    Sensor("pedal", 0x49, "Accelerator pedal", "%", lambda d: d[0] * 100 / 255, True, 0, 100,
           "Raw sensor value: often ~15–20% at rest and ~75–85% when floored.",
           "Position of the accelerator pedal sensor. The car reports the raw sensor reading, "
           "so it never shows a clean 0% or 100%. Watching this next to engine load shows how "
           "much you're asking for versus what the engine delivers."),
    Sensor("pedal2", 0x4A, "Accelerator pedal (2nd sensor)", "%", lambda d: d[0] * 100 / 255, False, 0, 100,
           "Backup sensor; tracks the first one at its own scale.",
           "Pedals have two independent sensors so the computer can detect a fault.", hidden=True),
    Sensor("boost", 0x0B, "Manifold pressure (boost)", "bar", lambda d: d[0], True, -1, 1.4,
           "Turbo engines: ~0 bar at idle, rising under load. Non-turbo petrol: below 0 (vacuum) at idle.",
           "Pressure in the intake manifold relative to outside air. Above 0 means a turbo is "
           "pushing air in; below 0 is engine vacuum (normal on non-turbo petrol engines, strongest "
           "at idle). The car reports absolute pressure; the dashboard subtracts outside air pressure."),
    Sensor("maf", 0x10, "Air flow (MAF)", "g/s", lambda d: u16(d) / 100, True, 0, 120,
           "A few g/s at warm idle (more for bigger engines); climbs steeply with rpm.",
           "How many grams of fresh air enter the engine every second, measured by the "
           "mass-air-flow sensor after the air filter. A reading stuck near 0 with the engine "
           "running points to a sensor or wiring problem (codes P0100–P0103).", nbytes=2),
    Sensor("rail", 0x23, "Fuel rail pressure", "bar", lambda d: u16(d) * 10 / 100, True, 0, 1800,
           "Common-rail diesels: a few hundred bar at idle, well over 1,000 bar under hard acceleration.",
           "Diesel engines keep fuel at very high pressure in a shared rail and the injectors spray "
           "it as a fine mist. If it can't reach what the computer asks for, you'd typically see poor "
           "pulling power and codes like P0087 (rail pressure too low).", nbytes=2),
    Sensor("coolant", 0x05, "Coolant temperature", "°C", lambda d: d[0] - 40, False, 0, 110,
           "Normal running ~80–100 °C. Diesels warm up slowly, especially at idle.",
           "Engine temperature. Avoid hard acceleration until it is above ~70 °C. If it "
           "never gets past ~70 °C on a long drive, the thermostat may be stuck open. If it "
           "goes past ~105 °C, stop and check the coolant level."),
    Sensor("iat", 0x0F, "Intake air temperature", "°C", lambda d: d[0] - 40, False, -10, 80,
           "Close to outside temperature when moving; rises in traffic and after heat-soak.",
           "Temperature of the air entering the engine. A reading of exactly -40 °C means the "
           "sensor is disconnected or open circuit (code P0113 usually goes with it)."),
    Sensor("oil_temp", 0x5C, "Oil temperature", "°C", lambda d: d[0] - 40, False, 0, 140,
           "Usually ~90–110 °C when fully warm; warms up more slowly than the coolant.",
           "Engine oil temperature. Oil protects best once it's warm, so go easy until it is."),
    Sensor("fuel_level", 0x2F, "Fuel level", "%", lambda d: d[0] * 100 / 255, False, 0, 100,
           "Roughly matches the fuel gauge.",
           "Fuel tank level as the car reports it. Many cars don't share this over standard OBD."),
    Sensor("stft", 0x06, "Short-term fuel trim", "%", lambda d: d[0] * 100 / 128 - 100, False, -25, 25,
           "Moves around near 0% (roughly ±10%) at warm idle and cruise.",
           "Petrol engines: quick corrections the computer makes to the fuel mix, second by second. "
           "Read it together with the long-term trim."),
    Sensor("ltft", 0x07, "Long-term fuel trim", "%", lambda d: d[0] * 100 / 128 - 100, False, -25, 25,
           "Usually within about ±10% on a healthy warm engine.",
           "Petrol engines: the correction the computer has learned over time. Large positive values "
           "(running lean: often an air leak or weak fuel supply) or large negative values (running "
           "rich) are worth a mechanic's look; codes P0171–P0175 usually come with them."),
    Sensor("egr_cmd", 0x2C, "EGR valve (commanded)", "%", lambda d: d[0] * 100 / 255, False, 0, 100,
           "Often open at idle and light cruise, closed under hard acceleration.",
           "The Exhaust Gas Recirculation valve feeds some exhaust back into the intake to "
           "lower combustion temperature and NOx emissions. This is how far the computer "
           "wants it open."),
    Sensor("egr_err", 0x2D, "EGR error", "%", lambda d: d[0] * 100 / 128 - 100, False, -100, 100,
           "Close to 0% means the valve follows commands. Large, persistent errors suggest a sticking valve.",
           "Difference between where the EGR valve actually is and where the computer asked "
           "it to be. EGR valves can clog over time (especially on diesels); a consistently large "
           "error often comes before EGR fault codes (P0400-series)."),
    Sensor("voltage", None, "Battery / charging", "V", None, False, 11, 15,
           "Engine off: 12.4–12.8 V healthy. Engine running: usually 13.2–14.8 V (alternator charging).",
           "Measured by the scanner at the OBD port (it can read slightly lower than at the battery). "
           "Below ~12.2 V with the engine off means a weak or discharged battery. Some newer cars with "
           "'smart' charging run below 13 V at times while driving; that can be normal for them."),
]

BY_KEY = {s.key: s for s in SENSORS}
BY_PID = {s.pid: s for s in SENSORS if s.pid is not None}

# Other mode-01 PIDs read occasionally (not plotted)
PID_STATUS = 0x01           # check-engine light, code count, self-test (readiness) status
PID_DIST_MIL = 0x21         # km driven with the check-engine light on
PID_WARMUPS_CLEARED = 0x30  # warm-ups since codes were cleared
PID_DIST_CLEARED = 0x31     # km driven since codes were cleared
PID_BARO = 0x33             # outside air pressure (kPa)
PID_MIN_MIL = 0x4D          # minutes run with the check-engine light on
PID_MIN_CLEARED = 0x4E      # minutes since codes were cleared

PID_NAMES = {
    0x01: "Check-engine light & self-test status", 0x04: "Engine load", 0x05: "Coolant temperature",
    0x06: "Short-term fuel trim", 0x07: "Long-term fuel trim",
    0x0B: "Intake manifold pressure", 0x0C: "Engine speed", 0x0D: "Vehicle speed",
    0x0E: "Ignition timing advance", 0x0F: "Intake air temperature", 0x10: "Mass air flow",
    0x11: "Throttle position", 0x1C: "OBD standard", 0x1F: "Run time since start",
    0x21: "Distance with check-engine light on", 0x23: "Fuel rail pressure (diesel)",
    0x2C: "Commanded EGR", 0x2D: "EGR error", 0x2F: "Fuel tank level",
    0x30: "Warm-ups since codes cleared", 0x31: "Distance since codes cleared",
    0x33: "Barometric pressure", 0x42: "Control module voltage", 0x46: "Ambient air temperature",
    0x49: "Accelerator pedal D", 0x4A: "Accelerator pedal E",
    0x4D: "Time with check-engine light on", 0x4E: "Time since codes cleared",
    0x5C: "Oil temperature", 0x5E: "Fuel rate",
}


def sensor_meta(supported: set[int] | None = None) -> list[dict]:
    out = []
    for s in SENSORS:
        if supported is not None and s.pid is not None and s.pid not in supported:
            continue
        out.append({k: getattr(s, k) for k in ("key", "pid", "name", "unit", "lo", "hi", "typical", "learn", "hidden", "fast")})
    return out
