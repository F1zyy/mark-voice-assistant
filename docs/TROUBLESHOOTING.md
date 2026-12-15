# Troubleshooting

## «Ошибка связи / Socket closed», status cycles «Марк на связи»

Stale WebSocket callbacks after a network change or a new wake trigger. Fix: force-stop Mark on the phone and reopen it (saved host/port/token survive). The app-side fix ignores callbacks from old sockets (`ws !== webSocket`) and reuses a live connection on `ACTION_WAKE_TRIGGERED`.

## TCP to 8765 times out but ping works

Windows Firewall classified the Tailscale adapter as Private, and inbound Block rules existed for Python. Apply `fix_tailscale_firewall_elevated.ps1` as admin, then check:

```powershell
Get-NetFirewallRule -DisplayName 'Mark Server 8765'
Get-NetConnectionProfile -InterfaceAlias Tailscale
```

Public profile + Allow rule is the working state. Also close ExitLag.

## «Марк не слышит»

Check microphone permission, notification «Ожидаю слово Марк», MIUI autostart/battery optimization, and that `MarkWakeService` is running. `MarkService` itself also does wake detection while a dialog connection is alive.

## Wrong action for an app name

Use `app_aliases` in `config.json` / `APP_ALIASES` in `mark_server.py`. EMB is now guarded so open-verb commands cannot route to volume/music.

## Settings show 192.168.31.35 / mark-2026

Old UI bug: settings fields were hardcoded. Fixed in `MainActivity.kt` (reads SharedPreferences). Reinstall the app if you still see it.

## Follow-up answer not accepted without «Марк»

Fixed in two places: server `awaiting_reply` no longer depends on a literal `?`; phone forces `TALK` mode on a late clarification answer. Requires rebuilt app **and** restarted server.

## Learning did not create a rule

Expected: learning only runs when FAST and EMB both miss and Qwen then succeeds with a `phone_*` tool. Wrong-but-successful EMB routes or CLARIFY paths do not trigger it.

## ExitLag / admin / UAC

- Stopping ExitLag service requires elevation; ask the user to close it via tray.
- Elevated scripts must be launched by the user with UAC approval.
- Never run `netsh winsock reset`, `netsh int ip reset`, or disable IPv6 with ExitLag installed.

## Useful logs

| File | Content |
|---|---|
| `mark_server.log` | client connects, routes, timings, learning events |
| `requests.log` | per-request transcript, route, tool, answer |
| `llama.log` | llama.cpp server |
| `mark.log` | desktop daemon |
| `mark_daemon.log` | daemon startup |

Read them with `Get-Content -Encoding UTF8` or Python `Path.read_text(encoding='utf-8')`; PowerShell 5.1 console may show mojibake.
