# Setup

## PC (Windows)

1. Python 3.12. Virtual environment: `jarvis\.venv`. Dependencies: `requirements.txt`.
2. Copy `config.example.json` → `config.json`, then set local paths and a random `server_token`. `config.json` is gitignored.
3. Models:
   - `models\Qwen3-4B-Q4_K_M.gguf` (~2.4 GB);
   - `models\voices\ru_RU-dmitri-medium.onnx` (Piper «Дмитрий»);
   - `models\sherpa-stream-ru2\` (desktop wake);
   - Whisper `small` downloaded on first use / via `download_models.py`.
   - `llama\llama-server.exe` + Vulkan DLLs in `llama\`.
4. Start the brain: `start_brain.bat` (llama.cpp), then `start_server.bat` (WebSocket server) and/or `start_mark.bat` (desktop daemon with tray).
5. Verify:
   ```powershell
   Get-NetTCPConnection -LocalPort 8765 -State Listen
   (Get-Content jarvis\requests.log -Tail 5)
   ```

### Server launcher detail

`start_server.bat` deliberately does **not** call `.venv\Scripts\pythonw.exe` directly. Windows Firewall had inbound Block rules for `python.exe`/`pythonw.exe`, so it launches `mark_server_python.exe` (a hardlink to the base interpreter) with `run_server_bootstrap.py`, which loads the venv `site-packages` (including `pywin32.pth`) and runs `mark_server.py` as `__main__`. `PYTHONIOENCODING=utf-8` is set. Do not «simplify» this back without re-checking firewall rules.

The elevated helper `fix_tailscale_firewall_elevated.ps1` creates the inbound Allow rule `Mark Server 8765`.

## Android (`android/MarkPhone`)

Build from an **ASCII path** (Cyrillic in path breaks Gradle). Example layout used here:

```
C:\Users\Robert\AppData\Local\Temp\opencode\markphone_build\
```

Tools that worked: Gradle `8.10.2` and JDK **21**. Android Studio's bundled JBR is Java 25 and is incompatible with Kotlin 2.0.21 — do not use it as `JAVA_HOME`.

```powershell
$env:JAVA_HOME='...\jdk21'
$env:GRADLE_USER_HOME='...\gradle_home'
gradle.bat -p <ascii-build-dir> assembleDebug --no-daemon --console=plain
```

`local.properties` must point `sdk.dir` to the Android SDK. APK appears at `app\build\outputs\apk\debug\app-debug.apk`.

### Installing on Xiaomi / MIUI

`adb install` is blocked (`INSTALL_FAILED_USER_RESTRICTED`). Reliable path:

```powershell
adb push app-debug.apk /data/local/tmp/mark.apk
adb shell pm install -r /data/local/tmp/mark.apk
```

`pm install -r` preserves app data (saved host/port/token). After installing, force-stop and reopen so the new services start cleanly.

### Phone permissions

Microphone, notifications (Android 13+), ignore battery optimizations, MIUI autostart, lock app in recents. Tailscale also needs VPN permission and should be exempt from battery optimization.

## First connection

Open Mark → gear → set `IP = 100.94.240.85` (or the current Tailscale IP), port `8765`, token from `config.json` → «Подключиться». Or launch with intent extras:

```powershell
adb shell am start -n com.example.markphone/.MainActivity \
  --ez auto_connect true --es host 100.94.240.85 --ei port 8765 --es token <TOKEN>
```
