# Car dashboard for Claude Code 🚗⚡

Plug a cheap Bluetooth OBD-II scanner into your car and get a live dashboard on your laptop: speed, rpm,
temperatures, battery, fault codes explained in plain English, every drive recorded, and a one-click
**used car check** you can run before you buy a second-hand car. Claude Code can then read your car's data
and answer questions about it.

It only **reads** the car. Nothing in this project can clear fault codes or change anything in the car.

> Unofficial community project, made with [Claude Code](https://claude.com/claude-code). Not affiliated with Anthropic or any car maker.

## What you need

- A car with an **OBD-II port**: a 16-pin socket, usually under the dashboard near the steering wheel. Most cars from the last ~15 years have one.
- An **ELM327 Bluetooth OBD-II scanner**. Get one that says **Bluetooth 4.0 / BLE** (often sold as "iOS compatible"): Macs can only talk to those.
- A laptop (Mac or Windows) with **Google Chrome** (or Edge). Safari and Firefox can't use Bluetooth from a web page.
- **Python 3.10+** and **[Claude Code](https://claude.com/claude-code)** (needs a paid Claude plan).

## Set it up with Claude Code (easiest)

Open Claude Code in an empty folder and paste:

```
Set up the open-source car dashboard from https://github.com/dilberdillu/claude-car-dashboard on this computer.
My car: [make, model, year, petrol/diesel]. My computer: [Mac/Windows].
Follow the repo's CLAUDE.md: install it, test it with the simulated car first,
then walk me through connecting my Bluetooth OBD scanner step by step.
```

## Set it up yourself

```bash
git clone https://github.com/dilberdillu/claude-car-dashboard.git
cd claude-car-dashboard
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip install -r requirements.txt
./run.sh --simulate                              # Windows: run.bat --simulate
```

`--simulate` runs a fake car so you can look around first (`--simulate petrol` gives a petrol car that looks recently "cleaned up", good for trying the used car check).

## Every time you use it

1. Turn the car's ignition **ON**, *then* plug in the scanner (its light comes on). Close any phone app that's connected to the scanner.
2. Start the dashboard: `./run.sh` (Windows: `run.bat`). Add `--car-name "Maruti Swift 2019"` to show your car's name.
3. It opens in Chrome at <http://127.0.0.1:8000>. Click **Connect scanner** and pick your scanner (often called **OBD BLE** or **OBDII**).
4. Keep that Chrome tab open: it carries the Bluetooth link.
5. Unplug the scanner when you're done: left plugged in, it slowly drains the car battery.

## What's in the dashboard

- **Live:** every reading your car shares over standard OBD, with charts. Tap **i** on any card to learn what it means and what's normal.
- **Trips:** every drive is recorded (distance, duration, idling, warm-up) with charts.
- **Health & codes:** quick health checks, fault codes (stored / pending / permanent) explained, the freeze frame, and what your car shares.
- **Used car check:** see below.

## Used car check

One button, about 1.5 minutes, nothing changed in the car:

| Check | What it tells you |
|---|---|
| Fault codes | Stored, pending and permanent codes, even when the check-engine light is off |
| Check-engine light history | km / minutes driven with the light on (if the car reports it) |
| Self-tests | The car's own emissions self-tests. They reset when codes are cleared or the battery is disconnected, so several unfinished ones are worth asking about |
| Since codes were cleared | km / warm-ups since codes were last cleared (if the car reports it) |
| Battery | Resting voltage with the engine off |
| 60-second idle test | Whether the warm idle stays steady, engine temperature, and charging voltage |

Then tick off the hand checklist (service records, RC and insurance, tyres, rust, flood signs, test drive) and print the report or save it as a PDF.

**What it can't see:** accident or repair history, rust, service records, the gearbox, ABS and airbag modules, and (on most cars) the real odometer reading. Codes and readings are clues, not a verdict: have a mechanic inspect any car before you pay.

## Ask Claude about the car

`mcp_server.py` is a read-only connector that lets Claude Code read the dashboard. Register it once (Claude Code does this for you if you used the prompt above):

```bash
claude mcp add car --scope project -- "$(pwd)/.venv/bin/python" "$(pwd)/mcp_server.py"
```

Then, with the dashboard running, ask Claude Code things like:

- "Run the used car check and explain every finding in simple words."
- "Read the fault codes and explain them. What should I check first?"
- "Compare my last 5 trips. Where am I idling the most?"

Tools: `get_live_data`, `get_recent_history`, `read_fault_codes`, `used_car_check`, `get_health_checks`, `sensor_guide`,
`list_trips`, `get_trip`, `query_database` (read-only SQL).

## Safety

- Don't look at the screen while driving. Give the laptop to a passenger, or check it when parked.
- Ask the owner before plugging a scanner into someone else's car.
- This is a hobby tool, not professional diagnostic equipment.

## Tested on

- Honda Jazz 2015 1.5 i-DTEC diesel (India), macOS, Chrome, ELM327 v1.5 Bluetooth LE scanner.
- Simulated petrol and diesel cars (`--simulate`).

Every car shares a different set of readings, and the dashboard only shows what yours supports. If it works (or doesn't) on your car,
open an issue with the make, model, year and scanner: that helps everyone.

## Files

| Path | What |
|---|---|
| `server.py` | Dashboard server and JSON API; owns the scanner |
| `static/index.html` | The dashboard page (also holds the Bluetooth LE link through Chrome) |
| `obdcar/elm.py` | ELM327 driver |
| `obdcar/bridge.py` | Relays scanner commands through Chrome's Web Bluetooth |
| `obdcar/sensors.py` | Readings, decoders, plain-language explanations |
| `obdcar/dtc.py` | Fault-code parsing and descriptions |
| `obdcar/logger.py` | Polling, trips, fault codes, health checks |
| `obdcar/usedcar.py` | The used car check |
| `obdcar/db.py` | SQLite storage (`data/car.db`) |
| `obdcar/sim.py` | Simulated cars for testing |
| `mcp_server.py` | Read-only Claude connector |

## License

MIT. Made by [@dhilber_ai](https://instagram.com/dhilber_ai) with Claude Code.
