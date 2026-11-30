"""Diagnostic Trouble Code (DTC) parsing and plain-language descriptions."""
from __future__ import annotations

from .elm import payloads

# Generic (SAE J2012) descriptions for common petrol and diesel codes. Anything else gets a category
# description from RANGES, and Claude can explain the specific code for the car's make.
DESCRIPTIONS = {
    "P0087": "Fuel rail/system pressure too low",
    "P0088": "Fuel rail/system pressure too high",
    "P0089": "Fuel pressure regulator performance",
    "P0093": "Fuel system large leak detected",
    "P0100": "Mass air flow (MAF) sensor circuit malfunction",
    "P0101": "Mass air flow (MAF) sensor range/performance",
    "P0102": "Mass air flow (MAF) sensor circuit low input",
    "P0103": "Mass air flow (MAF) sensor circuit high input",
    "P0105": "Manifold absolute pressure (MAP) sensor circuit",
    "P0106": "Manifold absolute pressure (MAP) sensor range/performance",
    "P0107": "Manifold absolute pressure (MAP) sensor circuit low",
    "P0108": "Manifold absolute pressure (MAP) sensor circuit high",
    "P0110": "Intake air temperature (IAT) sensor circuit",
    "P0111": "Intake air temperature (IAT) sensor range/performance",
    "P0112": "Intake air temperature (IAT) sensor circuit low (reads very hot / short)",
    "P0113": "Intake air temperature (IAT) sensor circuit high (reads very cold / open circuit)",
    "P0115": "Engine coolant temperature sensor circuit",
    "P0116": "Engine coolant temperature sensor range/performance",
    "P0117": "Engine coolant temperature sensor circuit low",
    "P0118": "Engine coolant temperature sensor circuit high",
    "P0128": "Coolant temperature below thermostat regulating temperature (thermostat may be stuck open)",
    "P0190": "Fuel rail pressure sensor circuit",
    "P0191": "Fuel rail pressure sensor range/performance",
    "P0192": "Fuel rail pressure sensor circuit low",
    "P0193": "Fuel rail pressure sensor circuit high",
    "P0201": "Injector circuit, cylinder 1", "P0202": "Injector circuit, cylinder 2",
    "P0203": "Injector circuit, cylinder 3", "P0204": "Injector circuit, cylinder 4",
    "P0234": "Turbocharger overboost condition",
    "P0237": "Turbo boost sensor circuit low", "P0238": "Turbo boost sensor circuit high",
    "P0299": "Turbocharger underboost (boost lower than expected)",
    "P0130": "Oxygen (O2) sensor circuit, bank 1 sensor 1", "P0131": "O2 sensor circuit low voltage, bank 1 sensor 1",
    "P0132": "O2 sensor circuit high voltage, bank 1 sensor 1", "P0133": "O2 sensor slow response, bank 1 sensor 1",
    "P0134": "O2 sensor no activity, bank 1 sensor 1", "P0135": "O2 sensor heater circuit, bank 1 sensor 1",
    "P0136": "O2 sensor circuit, bank 1 sensor 2", "P0137": "O2 sensor circuit low voltage, bank 1 sensor 2",
    "P0141": "O2 sensor heater circuit, bank 1 sensor 2",
    "P0171": "System too lean, bank 1 (often an air leak or weak fuel supply)",
    "P0172": "System too rich, bank 1", "P0174": "System too lean, bank 2", "P0175": "System too rich, bank 2",
    "P0120": "Throttle position sensor circuit", "P0121": "Throttle position sensor range/performance",
    "P0122": "Throttle position sensor circuit low", "P0123": "Throttle position sensor circuit high",
    "P0300": "Random/multiple cylinder misfire detected",
    "P0301": "Cylinder 1 misfire detected", "P0302": "Cylinder 2 misfire detected",
    "P0303": "Cylinder 3 misfire detected", "P0304": "Cylinder 4 misfire detected",
    "P0325": "Knock sensor circuit", "P0327": "Knock sensor circuit low",
    "P0351": "Ignition coil A circuit", "P0352": "Ignition coil B circuit",
    "P0353": "Ignition coil C circuit", "P0354": "Ignition coil D circuit",
    "P0430": "Catalyst system efficiency below threshold, bank 2",
    "P0440": "Evaporative emission (EVAP) system", "P0442": "EVAP system small leak detected",
    "P0455": "EVAP system large leak detected (often a loose fuel cap)", "P0456": "EVAP system very small leak detected",
    "P0505": "Idle air control system", "P0506": "Idle speed lower than expected", "P0507": "Idle speed higher than expected",
    "P0700": "Transmission control system (ask the gearbox computer for details)",
    "P0715": "Transmission input/turbine speed sensor circuit",
    "P0335": "Crankshaft position sensor circuit",
    "P0340": "Camshaft position sensor circuit",
    "P0380": "Glow plug circuit", "P0381": "Glow plug indicator circuit",
    "P0400": "Exhaust gas recirculation (EGR) flow malfunction",
    "P0401": "EGR flow insufficient",
    "P0402": "EGR flow excessive",
    "P0403": "EGR control circuit",
    "P0404": "EGR control circuit range/performance",
    "P0405": "EGR sensor A circuit low", "P0406": "EGR sensor A circuit high",
    "P0420": "Catalyst system efficiency below threshold",
    "P0470": "Exhaust pressure sensor",
    "P0500": "Vehicle speed sensor",
    "P0560": "System voltage malfunction",
    "P0562": "System voltage low", "P0563": "System voltage high",
    "P0600": "Serial communication link (engine computer)",
    "P0670": "Glow plug control module circuit",
    "P0671": "Glow plug circuit, cylinder 1", "P0672": "Glow plug circuit, cylinder 2",
    "P0673": "Glow plug circuit, cylinder 3", "P0674": "Glow plug circuit, cylinder 4",
    "P2002": "Diesel particulate filter efficiency below threshold",
    "P2263": "Turbo/supercharger boost system performance",
    "P2413": "EGR system performance",
    "U0100": "Lost communication with engine computer",
    "U0121": "Lost communication with ABS module",
    "U0155": "Lost communication with instrument cluster",
}

RANGES = [
    ("P00", "Fuel and air metering / auxiliary emission controls"),
    ("P01", "Fuel and air metering"),
    ("P02", "Fuel and air metering (injector circuit / turbo)"),
    ("P03", "Ignition system or misfire / glow plugs"),
    ("P04", "Auxiliary emission controls (EGR, catalyst, exhaust)"),
    ("P05", "Vehicle speed, idle control and auxiliary inputs"),
    ("P06", "Computer and auxiliary outputs"),
    ("P07", "Transmission"), ("P08", "Transmission"), ("P09", "Transmission"),
    ("P1", "Manufacturer-specific powertrain code"),
    ("P2", "Generic powertrain"), ("P3", "Powertrain"),
    ("C", "Chassis (brakes, ABS, steering, suspension)"),
    ("B", "Body (airbags, lights, comfort)"),
    ("U", "Network / communication between modules"),
]


def describe(code: str) -> str:
    if code in DESCRIPTIONS:
        return DESCRIPTIONS[code]
    for prefix, text in RANGES:
        if code.startswith(prefix):
            return f"{text} (no built-in description; ask Claude to explain {code} for your car's make)"
    return "Unknown code"


def decode_code(word: str) -> str:
    """'0113' -> 'P0113'."""
    first = int(word[0], 16)
    letter = "PCBU"[first >> 2]
    return f"{letter}{first & 0x3}{word[1:4]}"


def parse_dtc_reply(lines: list[str], mode: int, is_can: bool) -> list[str]:
    head = f"{mode + 0x40:02X}"
    codes: list[str] = []
    for p in payloads(lines):
        if not p.startswith(head):
            continue
        data = p[2:]
        if is_can:
            data = data[2:]  # CAN replies start with a count byte
        for i in range(0, len(data) - 3, 4):
            w = data[i:i + 4]
            if w == "0000":
                continue
            c = decode_code(w)
            if c not in codes:
                codes.append(c)
    return codes
