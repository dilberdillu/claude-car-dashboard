"""A fake ELM327 + car, so the dashboard can be developed and tested without a car.

It answers the same AT/OBD commands as a real scanner. Two cars:
  diesel  a small common-rail turbo-diesel with two stored fault codes (light off), engine already running
  petrol  a non-turbo petrol car that looks recently "cleaned up": codes cleared 18 km ago, three
          self-tests unfinished, one pending code. It starts with the engine OFF (ignition ON) so
          the used-car check's battery test and "start the engine" step can be tried.
Both idle for a couple of minutes, then loop a short drive: pull away, cruise, slow down, stop.
"""
from __future__ import annotations

import math
import random
import time

from .elm import ELM327


def _bitmaps(pids: set[int]) -> dict[str, str]:
    """Answers for 0100 / 0120 / 0140 ... describing which PIDs the car supports."""
    out = {}
    for base in range(0, 0xE0, 0x20):
        bits = 0
        for p in pids:
            if base < p <= base + 32:
                bits |= 1 << (32 - (p - base))
        out[f"01{base:02X}"] = f"41{base:02X}{bits:08X}"
        if base + 0x20 not in pids:
            break
    return out


PROFILES = {
    "diesel": {
        "pids": {0x01, 0x04, 0x05, 0x0B, 0x0C, 0x0D, 0x0F, 0x10, 0x1C, 0x20, 0x21, 0x23, 0x2C, 0x2D, 0x40, 0x49, 0x4A},
        "engine_off_s": 0, "idle_s": 100, "idle_rpm": 790, "coolant0": 30.0,
        "status": "4101020E8000",            # 2 codes, light off, diesel, all 3 self-tests complete
        "stored": "430201130102", "pending": "4700", "permanent": "4A00",
        "freeze": {"0C": "0C30", "0D": "00", "05": "5A", "04": "33", "0F": "47", "10": "0000", "0B": "65"},
        "extra": {"0121": "41210000"},
        "vin": "SIMULATEDDIESEL01",
    },
    "petrol": {
        "pids": {0x01, 0x04, 0x05, 0x06, 0x07, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x1C, 0x1F, 0x20, 0x21, 0x2F,
                 0x30, 0x31, 0x33, 0x40, 0x42, 0x46, 0x49, 0x4A, 0x4D, 0x4E, 0x5C},
        "engine_off_s": 25, "idle_s": 140, "idle_rpm": 760, "coolant0": 72.0,
        "status": "410100076525",            # no codes, light off, petrol, 3 of 7 self-tests unfinished
        "stored": "4300", "pending": "47010171", "permanent": "4A00",
        "freeze": {},
        "extra": {"0121": "41210000", "0130": "413004", "0131": "41310012", "0133": "413364",
                  "014D": "414D0000", "014E": "414E005F"},
        "vin": "SIMULATEDPETROL01",
    },
}


class SimulatedELM(ELM327):
    def __init__(self, profile: str = "diesel", *_, **__):
        super().__init__(port=f"SIMULATED ({profile})")
        self.p = PROFILES[profile]
        self.supported_map = _bitmaps(self.p["pids"])
        self.t0 = time.time()
        self.coolant = self.p["coolant0"]

    def connect(self) -> None:
        self.adapter_version = "ELM327 v1.5 (simulated)"
        self.protocol = "A7"
        self.t0 = time.time()

    def close(self) -> None:
        pass

    def _state(self):
        t = time.time() - self.t0
        p = self.p
        if t < p["engine_off_s"]:
            return {"on": False, "speed": 0, "rpm": 0, "load": 0, "pedal": 16, "map": 100, "maf": 0, "rail": 0,
                    "coolant": self.coolant, "iat": 31, "egr": 0, "throttle": 13}
        t -= p["engine_off_s"]
        if t < p["idle_s"]:
            speed, rpm, load, pedal = 0, p["idle_rpm"], 18, 16
        else:
            t = (t - p["idle_s"]) % 160
            if t < 25:
                f = t / 25
                speed, rpm, load, pedal = 60 * f, 1400 + 1500 * ((f * 3) % 1), 70, 55
            elif t < 100:
                speed, rpm, load, pedal = 60 + 8 * math.sin(t / 7), 1850 + 80 * math.sin(t / 5), 35, 28
            elif t < 130:
                f = (t - 100) / 30
                speed, rpm, load, pedal = 60 * (1 - f), 1200 - 300 * f, 8, 16
            else:
                speed, rpm, load, pedal = 0, p["idle_rpm"], 18, 16
        rpm += random.uniform(-15, 15)
        self.coolant = min(90.0, self.coolant + 0.01)
        diesel = 0x23 in p["pids"]
        if diesel:
            boost = max(0.0, (load - 25) / 45) * 1.1 * min(1, rpm / 1800)
            mp = 101 + boost * 100
        else:
            mp = 30 + load * 0.8
        return {"on": True, "speed": max(0, speed), "rpm": rpm, "load": load, "pedal": pedal,
                "map": mp, "maf": 8 + rpm / 4000 * 25 + max(0, mp - 101) * 0.4, "rail": 300 + load * 14,
                "coolant": self.coolant, "iat": 31, "egr": 40 if load < 40 else 0, "throttle": 13 + (pedal - 16) * 1.2}

    def _raw(self, cmd: str, timeout: float = 5.0) -> str:
        time.sleep(0.02)
        cmd, p = cmd.upper(), self.p
        s = self._state()
        if cmd == "ATRV":
            return f"{(14.1 if s['on'] else 12.6) + random.uniform(-0.1, 0.1):.1f}V"
        if cmd == "ATDPN":
            return "A7"
        if cmd == "ATI":
            return self.adapter_version or "ELM327 v1.5"
        if cmd.startswith("AT"):
            return "OK"
        if cmd in self.supported_map:
            return self.supported_map[cmd]
        if cmd == "03":
            return p["stored"]
        if cmd == "07":
            return p["pending"]
        if cmd == "0A":
            return p["permanent"]
        if cmd == "04":
            return "NO DATA"   # this project never clears codes
        if cmd == "0101":
            return p["status"]
        if cmd in p["extra"]:
            return p["extra"][cmd]
        if cmd == "0902":
            vin = p["vin"].encode().hex().upper()
            return "014\n0:490201" + vin[:6] + "\n1:" + vin[6:20] + "\n2:" + vin[20:]
        if cmd == "020200":
            return "420200" + ("0102" if p["freeze"] else "0000")
        if cmd.startswith("02") and len(cmd) == 6:  # freeze frame
            pid = cmd[2:4]
            return f"42{pid}00{p['freeze'][pid]}" if pid in p["freeze"] else "NO DATA"
        if cmd.startswith("01") and len(cmd) > 4 and len(cmd) % 2 == 0:
            # several PIDs in one request, as CAN cars allow: answer the supported ones in one reply
            body = ""
            for i in range(2, len(cmd), 2):
                one = self._raw("01" + cmd[i:i + 2])
                if one.startswith("41"):
                    body += one[2:]
            return "41" + body if body else "NO DATA"
        if len(cmd) == 4 and cmd.startswith("01") and int(cmd[2:], 16) not in p["pids"]:
            return "NO DATA"
        enc = {
            "010C": f"410C{int(s['rpm'] * 4):04X}",
            "010D": f"410D{int(s['speed']):02X}",
            "0104": f"4104{int(s['load'] * 255 / 100):02X}",
            "0111": f"4111{int(s['throttle'] * 255 / 100):02X}",
            "0149": f"4149{int(s['pedal'] * 255 / 100):02X}",
            "014A": f"414A{int(s['pedal'] * 0.5 * 255 / 100):02X}",
            "010B": f"410B{int(s['map']):02X}",
            "0110": f"4110{int(s['maf'] * 100):04X}",
            "0123": f"4123{int(s['rail'] * 10):04X}",
            "0105": f"4105{int(s['coolant'] + 40):02X}",
            "010F": f"410F{int(s['iat'] + 40):02X}",
            "015C": f"415C{int(s['coolant'] - 4 + 40):02X}",
            "012F": f"412F{int(0.45 * 255):02X}",
            "0106": f"4106{int((random.uniform(-3, 3) + 100) * 128 / 100):02X}",
            "0107": f"4107{int((4 + 100) * 128 / 100):02X}",
            "012C": f"412C{int(s['egr'] * 255 / 100):02X}",
            "012D": f"412D{int((random.uniform(-4, 4) + 100) * 128 / 100):02X}",
        }
        return enc.get(cmd, "NO DATA")
