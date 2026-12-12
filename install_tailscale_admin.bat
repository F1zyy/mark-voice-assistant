@echo off
chcp 65001 >nul
echo Enter your administrator password when prompted.
echo (Use your usual Windows account password.)
runas /user:%USERDOMAIN%\%USERNAME% "powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\Robert\AppData\Local\Temp\opencode\install_tailscale_elevated.ps1"
echo.
echo Check jarvis\tailscale-install-result.txt for the result.
pause
