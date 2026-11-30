"""Talk to the scanner's Bluetooth Low Energy side ("OBD BLE") through Chrome.

macOS won't let command-line programs use Bluetooth LE without a permission they can't get,
but Chrome can (Web Bluetooth). So the dashboard page connects to the scanner and relays
ELM327 commands: this server sends a command over a WebSocket, the page writes it to the
scanner, and sends back everything the scanner said up to its '>' prompt.
"""
from __future__ import annotations

import asyncio
import queue
import threading
import time

from .elm import ELM327, AdapterLost

NOT_CONNECTED = ("Scanner not connected. In the dashboard (in Chrome), click \"Connect scanner\" and "
                 "choose OBD BLE.")


class Bridge:
    def __init__(self):
        self.ws = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ble = False
        self.device_name: str | None = None
        self.q: queue.Queue = queue.Queue()
        self.lock = threading.Lock()
        self.next_id = 0

    # ---- called from the WebSocket handler (event loop) ----
    def attach(self, ws, loop):
        if self.ws is not None and self.ws is not ws:
            self.q.put(None)  # wake anyone waiting on the old page
        self.ws, self.loop = ws, loop

    def detach(self, ws):
        if self.ws is ws:
            self.ws, self.ble = None, False
            self.q.put(None)

    def on_message(self, msg: dict):
        if msg.get("type") == "status":
            self.ble = bool(msg.get("ble"))
            self.device_name = msg.get("name") or self.device_name
            if not self.ble:
                self.q.put(None)
        elif "id" in msg:
            self.q.put(msg)

    # ---- called from the logger thread ----
    @property
    def ready(self) -> bool:
        return self.ws is not None and self.ble

    def request(self, cmd: str, timeout: float) -> str:
        with self.lock:
            if not self.ready:
                raise AdapterLost(NOT_CONNECTED)
            while not self.q.empty():
                self.q.get_nowait()
            self.next_id += 1
            rid = self.next_id
            send = asyncio.run_coroutine_threadsafe(
                self.ws.send_json({"id": rid, "cmd": cmd, "timeout": int(timeout * 1000)}), self.loop)
            try:
                send.result(3)
            except Exception as e:
                raise AdapterLost(f"Lost the dashboard page that holds the scanner: {e}") from e
            deadline = time.time() + timeout + 2
            while True:
                left = deadline - time.time()
                try:
                    m = self.q.get(timeout=max(0.05, left))
                except queue.Empty:
                    raise AdapterLost(f"Scanner stopped responding (command {cmd})")
                if m is None:
                    raise AdapterLost("Scanner disconnected (Bluetooth dropped or the dashboard tab was closed)")
                if m.get("id") == rid:
                    if m.get("error"):
                        raise AdapterLost(f"Scanner stopped responding (command {cmd})")
                    return m.get("text", "")


class BridgeELM(ELM327):
    """ELM327 driver whose bytes travel through the browser instead of a serial port."""
    no_answer_msg = ("Connected to the scanner over Bluetooth LE, but it isn't answering. Unplug it, "
                     "turn the ignition ON, plug it back in, then click \"Connect scanner\" again.")

    def __init__(self, bridge: Bridge):
        super().__init__(port="Chrome Bluetooth (OBD BLE)")
        self.bridge = bridge

    def _open(self) -> None:
        if not self.bridge.ready:
            raise AdapterLost(NOT_CONNECTED)

    def close(self) -> None:
        pass  # the page owns the Bluetooth connection

    def _raw(self, cmd: str, timeout: float = 5.0) -> str:
        text = self.bridge.request(cmd, timeout)
        text = text.split(">")[0]
        return "".join(ch for ch in text if ch.isprintable() or ch in "\r\n")
