#!/bin/bash
# Start the car dashboard (macOS / Linux). On a Mac it also keeps the computer awake while it runs.
#   ./run.sh                      real car (connect the scanner from the dashboard in Chrome)
#   ./run.sh --simulate           fake diesel car
#   ./run.sh --simulate petrol    fake petrol car
#   ./run.sh --car-name "Maruti Swift 2019"
cd "$(dirname "$0")"
if command -v caffeinate >/dev/null; then exec caffeinate -i .venv/bin/python server.py "$@"; fi
exec .venv/bin/python server.py "$@"
