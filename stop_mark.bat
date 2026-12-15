@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" desktop_instance.py
