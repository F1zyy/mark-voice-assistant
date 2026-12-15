@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" brain_launcher.py
if errorlevel 1 (
  pause
  exit /b 1
)
