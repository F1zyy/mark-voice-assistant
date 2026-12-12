@echo off
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -like '*mark_daemon.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
