@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Missing .venv - see docs\SETUP.md
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "mark_daemon.py"
