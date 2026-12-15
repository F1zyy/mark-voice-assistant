# Maintenance / handoff procedures

## Rebuild the LOCAL app (do not touch `share`)

Rebuilding for testing/improvement is separate from preparing the Telegram package.

1. Copy changed Kotlin sources from
   `jarvis\android\MarkPhone\app\src\main\java\com\example\markphone\`
   into the ASCII build dir
   `C:\Users\Robert\AppData\Local\Temp\opencode\markphone_build\app\src\main\java\com\example\markphone\`.
2. Build:
   ```powershell
   $env:JAVA_HOME='C:\Users\Robert\AppData\Local\Temp\opencode\jdk21'
   $env:GRADLE_USER_HOME='C:\Users\Robert\AppData\Local\Temp\opencode\gradle_home'
   & 'C:\Users\Robert\AppData\Local\Temp\opencode\gradle-8.10.2\bin\gradle.bat' `
     -p 'C:\Users\Robert\AppData\Local\Temp\opencode\markphone_build' `
     assembleDebug --no-daemon --console=plain
   ```
3. Install locally:
   ```powershell
   adb push <apk> /data/local/tmp/mark.apk
   adb shell pm install -r /data/local/tmp/mark.apk
   adb shell am force-stop com.example.markphone
   adb shell am start -n com.example.markphone/.MainActivity --ez auto_connect true --es host <IP> --ei port 8765 --es token <TOKEN>
   ```
4. Optionally refresh `jarvis\android\MarkPhone\app-debug.apk` (gitignored). **Leave `share\MarkPhone.apk` alone** unless explicitly preparing a new external package (then also update `share\README.txt` and `share\SHA256.txt`).

`Temp\opencode\jdk21`, `gradle-8.10.2`, `markphone_build`, `PortableGit` are temporary tools — they may disappear after cleanup. Re-download if missing:
- JDK 21: `https://aka.ms/download-jdk/microsoft-jdk-21-windows-x64.zip`
- Gradle: `https://services.gradle.org/distributions/gradle-8.10.2-bin.zip`
- Portable Git is only needed because `git` is not on PATH.

## PC-side changes

Python code lives in `jarvis\*.py`; no build step. After editing `mark_server.py` / `encoder_router.py` / `router_learn.py`:

```powershell
& 'jarvis\.venv\Scripts\python.exe' -m py_compile jarvis\mark_server.py
# restart server
Get-CimInstance Win32_Process -Filter "name like '%python%'" | Where-Object { $_.CommandLine -match 'mark_server.py' } | Stop-Process -Force
Start-Process 'jarvis\start_server.bat' -WorkingDirectory 'jarvis'
```

Config changes require a server restart.

## Git workflow

```powershell
$git='C:\Users\Robert\AppData\Local\Temp\opencode\PortableGit\cmd\git.exe'
$repo='C:\Users\Robert\Documents\Проект по умолчанию\jarvis'
& $git -C $repo status --short
& $git -C $repo add -A
& $git -C $repo commit -m "..."
```

**No remote is configured.** To put the project on GitHub the user must provide a repository URL and credentials, then:

```powershell
& $git -C $repo remote add origin https://github.com/<user>/<repo>.git
& $git -C $repo push -u origin master
```

Use a personal access token (HTTPS) or SSH key; never commit the token or `config.json`. Large model files are gitignored; use Git LFS or external download if they truly must live in GitHub.

## Documentation

All handoff documentation is in `jarvis\docs\`. When behavior changes, update the relevant file there and commit it together with the code. Keep `docs\HANDOFF.md` current with the latest Tailscale IPs, commit hash, and known limitations.

## Safety reminders

- Keep rollback scripts for network tweaks (see root `AGENTS.md`).
- Do not add real secrets to tracked files; `config.example.json` uses `CHANGE_ME_TOKEN`.
- Do not overwrite `share\MarkPhone.apk` accidentally when rebuilding locally.
