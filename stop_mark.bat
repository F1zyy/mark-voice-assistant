@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" -m mark.desktop.instance
