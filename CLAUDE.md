# Notes for Claude Code

This project reads a car through an ELM327 OBD-II scanner and shows a local dashboard. When a user asks you
to set it up, do this:

1. **Install:** create `.venv` with Python 3.10+ and `pip install -r requirements.txt`. On Windows use
   `.venv\Scripts\python.exe`; on macOS/Linux `.venv/bin/python`.
2. **Register the read-only connector** for this project, with absolute paths for their OS:
   `claude mcp add car --scope project -- <abs path to venv python> <abs path to mcp_server.py>`
   (Tell the user to approve the `car` server when Claude Code asks, and that a restart of Claude Code may be needed.)
3. **Test with a fake car first:** `./run.sh --simulate --no-browser` (Windows: `run.bat --simulate --no-browser`),
   check `http://127.0.0.1:8000/api/status` answers, then stop it. Use `--simulate petrol` to try the used car check.
4. **Walk them through the real car**, one step at a time, waiting for them each time:
   ignition ON → plug in scanner → `./run.sh --car-name "<their car>"` → in Chrome click **Connect scanner** →
   pick the scanner (often "OBD BLE"/"OBDII"; use **Other device…** if it's not listed).
   - macOS: Chrome may need Bluetooth permission (System Settings → Privacy & Security → Bluetooth → Google Chrome).
   - Classic-Bluetooth-only scanners don't work with Chrome on a Mac. On Windows they appear as a COM port after pairing:
     `run.bat --transport serial --serial COM5`.
   - If the car doesn't answer: unplug the scanner, ignition ON, plug it back in, reconnect.
5. When it's running, show them the **Used car check** tab and the `used_car_check` tool.

## Rules

- **Keep it read-only.** Never add code that clears fault codes (mode 04), sends mode 08/2F/31 commands, or writes to the car.
  `server.py`'s debug endpoint only allows mode 01/09 reads and a few AT commands; keep it that way.
- Don't tell a user a car is fine to buy from OBD data alone. It can't see accidents, rust, service history, gearbox,
  ABS, airbags or (on most cars) the real odometer. Fault codes are clues; a mechanic decides.
- Remind users not to look at the screen while driving.
- Readings differ by car: only standard OBD-II (SAE J1979) PIDs are used, and the dashboard shows only what the car supports.
