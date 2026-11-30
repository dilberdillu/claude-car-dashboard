"""Minimal, thread-safe ELM327 driver over a serial port (Bluetooth Classic SPP on macOS)."""
from __future__ import annotations

import re
import shutil
import subprocess
import threading
import time

import serial

ERROR_REPLIES = (
    "NO DATA", "UNABLE TO CONNECT", "CAN ERROR", "BUS ERROR", "BUS BUSY",
    "STOPPED", "BUFFER FULL", "DATA ERROR", "FB ERROR", "LV RESET", "ERROR", "?",
)


class AdapterLost(ConnectionError):
    """The serial link to the adapter is gone (out of range, unplugged, Bluetooth dropped)."""


def payloads(lines: list[str]) -> list[str]:
    """Turn ELM327 response lines into one hex payload per ECU reply.

    Handles ISO-TP multi-frame replies, which the ELM prints as:
        014            <- total byte count (hex)
        0:4902014D414B
        1:...
    """
    out: list[str] = []
    cur: str | None = None
    length: int | None = None

    def flush():
        nonlocal cur, length
        if cur is not None:
            out.append(cur[: length * 2] if length else cur)
        cur, length = None, None

    for ln in lines:
        ln = ln.replace(" ", "").upper()
        frame = re.fullmatch(r"([0-9A-F]):([0-9A-F]*)", ln)
        if re.fullmatch(r"[0-9A-F]{3}", ln):
            flush()
            length, cur = int(ln, 16), ""
        elif frame and cur is not None:
            cur += frame.group(2)
        elif re.fullmatch(r"[0-9A-F]+", ln):
            flush()
            out.append(ln)
    flush()
    return out


class ELM327:
    no_answer_msg = ("Scanner isn't answering over Bluetooth. Make sure it's plugged in with its light on, "
                     "then connect OBDII from the Mac's Bluetooth menu (or System Settings > Bluetooth).")

    def __init__(self, port: str = "/dev/cu.OBDII", baud: int = 38400, bt_address: str | None = None):
        self.port = port
        self.bt_address = bt_address
        self.bt_note: str | None = None
        # On macOS, closing the port drops the Bluetooth link and it won't come back by itself,
        # so once the scanner has answered we keep the port open for the life of the program.
        self.answered = False
        self.baud = baud
        self.ser: serial.Serial | None = None
        self.lock = threading.RLock()
        self.adapter_version: str | None = None
        self.protocol: str | None = None

    # ---- connection -------------------------------------------------------
    def _bt_connect(self) -> None:
        """macOS doesn't always bring up the Bluetooth link when the port is opened; ask it to, via blueutil."""
        self.bt_note = None
        exe = shutil.which("blueutil") or ("/opt/homebrew/bin/blueutil" if shutil.os.path.exists("/opt/homebrew/bin/blueutil") else None)
        if not (self.bt_address and exe):
            return
        try:
            r = subprocess.run([exe, "--is-connected", self.bt_address], capture_output=True, text=True, timeout=10)
            if r.returncode != 0:
                self.bt_note = ("blueutil has no Bluetooth permission here. Run ./run.sh from Terminal and allow "
                                "Bluetooth when macOS asks (System Settings > Privacy & Security > Bluetooth).")
                return
            if r.stdout.strip() != "1":
                subprocess.run([exe, "--connect", self.bt_address], capture_output=True, text=True, timeout=20)
                time.sleep(1)
        except (subprocess.TimeoutExpired, OSError) as e:
            self.bt_note = f"blueutil failed: {e}"

    def _open(self) -> None:
        if self.ser is None:
            self._bt_connect()
            try:
                self.ser = serial.Serial(self.port, self.baud, timeout=0.2)
            except (serial.SerialException, OSError) as e:
                raise AdapterLost(f"Can't open {self.port}: {e}") from e
            time.sleep(0.5)

    def connect(self) -> None:
        with self.lock:
            self._open()
            # Quick single try while we've never heard from the scanner: macOS only links an
            # *freshly opened* port to a Bluetooth connection, so we reopen often until it answers.
            tries = 3 if self.answered else 1
            for attempt in range(tries):
                try:
                    self._raw("ATZ", timeout=4 if self.answered else 2.5)
                    self.answered = True
                    break
                except AdapterLost:
                    if attempt == tries - 1:
                        raise AdapterLost(self.no_answer_msg + (f" ({self.bt_note})" if self.bt_note else ""))
                    time.sleep(1)
            time.sleep(0.5)
            for c in ("ATE0", "ATL0", "ATS0", "ATH0", "ATAT1", "ATSP0"):
                self._raw(c)
            self.adapter_version = self._raw("ATI").strip() or None
            # First real request makes the adapter search for the car's protocol.
            first = self.query("0100", timeout=20)
            if not payloads(first):
                raise AdapterLost(
                    "Adapter answered but the car didn't. Is the ignition ON? "
                    f"(reply: {' '.join(first) or 'nothing'})"
                )
            self.protocol = self._raw("ATDPN").strip()

    def close(self) -> None:
        with self.lock:
            if self.ser is not None:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None

    @property
    def is_can(self) -> bool:
        p = (self.protocol or "").upper().lstrip("A")
        return p in {"6", "7", "8", "9", "A", "B", "C"}

    # ---- low level --------------------------------------------------------
    def _raw(self, cmd: str, timeout: float = 5.0) -> str:
        """Send one command, return everything up to the '>' prompt."""
        if self.ser is None:
            raise AdapterLost("Not connected")
        try:
            self.ser.reset_input_buffer()
            self.ser.write((cmd + "\r").encode())
            buf = b""
            end = time.time() + timeout
            while time.time() < end:
                chunk = self.ser.read(self.ser.in_waiting or 1)
                if chunk:
                    buf += chunk
                    if b">" in buf:
                        break
            else:
                raise AdapterLost(f"Adapter stopped responding (command {cmd})")
        except AdapterLost:
            raise
        except (serial.SerialException, OSError) as e:
            self.close()
            self.answered = False
            raise AdapterLost(f"Bluetooth link lost: {e}") from e
        text = buf.decode(errors="replace").split(">")[0]
        return "".join(ch for ch in text if ch.isprintable() or ch in "\r\n")

    def query(self, cmd: str, timeout: float = 5.0) -> list[str]:
        """Send a command, return cleaned reply lines ([] on NO DATA etc.)."""
        with self.lock:
            text = self._raw(cmd, timeout=timeout)
        lines = []
        for ln in text.replace("\r", "\n").split("\n"):
            ln = ln.strip()
            if not ln or ln.replace(" ", "") == cmd or ln.startswith(("SEARCHING", "BUS INIT")):
                continue
            if ln in ERROR_REPLIES or ln.startswith("UNABLE"):
                return []
            lines.append(ln)
        return lines

    # ---- OBD helpers ------------------------------------------------------
    def request(self, mode: int, pid: int | None = None, extra: str = "", timeout: float = 5.0) -> bytes | None:
        """Send mode/pid, return the data bytes after the echoed mode+pid (first ECU that answers)."""
        cmd = f"{mode:02X}" + (f"{pid:02X}" if pid is not None else "") + extra
        head = f"{mode + 0x40:02X}" + (f"{pid:02X}" if pid is not None else "") + extra
        for p in payloads(self.query(cmd, timeout=timeout)):
            if p.startswith(head):
                try:
                    return bytes.fromhex(p[len(head):])
                except ValueError:
                    continue
        return None

    def request_multi(self, pids: list[int], nbytes: dict[int, int], timeout: float = 5.0) -> dict[int, bytes]:
        """Ask for up to 6 mode-01 PIDs in one request (CAN cars). Returns {pid: data bytes}."""
        cmd = "01" + "".join(f"{p:02X}" for p in pids)
        for p in payloads(self.query(cmd, timeout=timeout)):
            if not p.startswith("41") or len(p) % 2:
                continue
            data, out, i = bytes.fromhex(p[2:]), {}, 0
            while i < len(data):
                n = nbytes.get(data[i])
                if n is None or i + 1 + n > len(data):
                    break
                out[data[i]] = data[i + 1:i + 1 + n]
                i += 1 + n
            return out
        return {}

    def voltage(self) -> float | None:
        with self.lock:
            v = self._raw("ATRV").strip().rstrip("V")
        try:
            return float(v)
        except ValueError:
            return None

    def supported_pids(self) -> set[int]:
        """Walk PIDs 00, 20, 40, ... and collect the supported mode-01 PIDs."""
        supported: set[int] = set()
        base = 0
        while base <= 0xE0:
            data = self.request(1, base)
            if not data or len(data) < 4:
                break
            bits = int.from_bytes(data[:4], "big")
            for i in range(32):
                if bits & (1 << (31 - i)):
                    supported.add(base + i + 1)
            if base + 0x20 not in supported:
                break
            base += 0x20
        return supported

    def vin(self) -> str | None:
        data = self.request(9, 2, timeout=8)
        if not data:
            return None
        if self.is_can and data[:1] == b"\x01":
            data = data[1:]  # CAN replies carry a 'number of data items' byte
        text = "".join(chr(b) for b in data if 32 < b < 127)
        return text or None
