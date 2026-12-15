@echo off
cd /d "%~dp0..\.."
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m mark.core --text %*
pause
