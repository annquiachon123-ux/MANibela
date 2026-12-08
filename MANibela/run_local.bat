@echo off
REM Starts MANibela on your own computer (Windows).
REM Needs Python 3.10, 3.11 or 3.12 (MediaPipe does not support newer versions yet).
cd /d "%~dp0backend"

if not exist .venv (
  echo Creating virtual environment...
  py -3.11 -m venv .venv || py -3.12 -m venv .venv || py -3.10 -m venv .venv || python -m venv .venv
)

call .venv\Scripts\activate
echo Installing requirements (first run takes a few minutes)...
pip install -r requirements.txt

echo.
echo Open http://localhost:8000 in your browser. Press Ctrl+C to stop.
uvicorn main:app --host 127.0.0.1 --port 8000
