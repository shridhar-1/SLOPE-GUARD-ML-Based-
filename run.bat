@echo off
title SLOPE-SENSE website
cd /d "%~dp0"
echo Installing Flask (first run only)...
python -m pip install -q --disable-pip-version-check flask
if errorlevel 1 (
  echo.
  echo Python was not found. Install it from python.org and tick
  echo "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)
echo.
echo Starting on http://localhost:5000   (close this window to stop)
echo.
python app.py
pause
