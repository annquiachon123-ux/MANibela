#!/usr/bin/env bash
# Starts MANibela on your own computer (macOS / Linux). Needs Python 3.10-3.12.
set -e
cd "$(dirname "$0")/backend"
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
echo "Open http://localhost:8000 in your browser. Press Ctrl+C to stop."
uvicorn main:app --host 127.0.0.1 --port 8000
