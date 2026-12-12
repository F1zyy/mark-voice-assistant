@echo off
chcp 65001 >nul
echo Requesting administrator rights via UAC...
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\Robert\AppData\Local\Temp\opencode\elevate_tailscale.ps1"
echo.
echo If a UAC window appeared, click Yes and wait for the installer.
echo Result: jarvis\tailscale-install-result.txt
pause
