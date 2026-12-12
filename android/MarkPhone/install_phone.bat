@echo off
cd /d "%~dp0"
set ADB=C:\Users\Robert\AppData\Local\Android\Sdk\platform-tools\adb.exe
"%ADB%" kill-server
"%ADB%" start-server
"%ADB%" devices
"%ADB%" install -r "app-debug.apk"
pause
