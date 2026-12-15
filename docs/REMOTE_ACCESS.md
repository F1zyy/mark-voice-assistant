# Remote access (Tailscale)

## Current topology

- PC `desktop-e00r38i`: `100.94.240.85`
- Xiaomi 13: `100.116.134.55`
- realme gt-neo-3t (other person): `100.79.208.90`, account `danfox0205@`
- tailnet owner: `saidkaziev2006@`

## Windows side

- Tailscale CLI: `C:\Program Files\Tailscale\tailscale.exe`
- `tailscale status` should show the PC and both phones.
- Inbound firewall rule: `Mark Server 8765` (Allow, TCP 8765, Profile Any), created by `fix_tailscale_firewall_elevated.ps1`.
- Block rules for `python.exe` / `pythonw.exe` were disabled; `Set-NetFirewallProfile -Profile Private -NotifyOnListen False`; Tailscale adapter category set to Public.
- ExitLag must be off; its filter driver blocks the tunnel/TCP.

## Phone side

- Tailscale app installed from official universal APK (`pkgs.tailscale.com/stable/tailscale-android-universal-1.106.5.apk`); Play Market/GetApps are unreliable in RU.
- Log into the same tailnet. Android can hold one active tailnet profile at a time: if the phone shows the wrong tailnet, switch profile or re-auth via «other sign-in method» and choose the correct tailnet.
- Mark app config: host `100.94.240.85`, port `8765`, token from `config.json`.
- Auto-reconnect exists, but after network/tunnel changes force-stop and reopen the app to clear stale WebSocket callbacks.

## Telegram share kit

Located in `jarvis\share\`:

| File | Note |
|---|---|
| `MarkPhone.apk` | APK prepared for Telegram; do **not** overwrite when rebuilding the local app |
| `Tailscale-1.106.5-universal.apk` | official, checksum verified |
| `README.txt` | Russian install instructions |
| `SHA256.txt` | checksums |
| `.gitignore` | ignores `*.apk` |

`share\MarkPhone.apk` is intentionally an older build than the locally installed app; it is the stable package for external sharing. If it must be updated, do it explicitly and update `README.txt`/`SHA256.txt`.

## Adding another person

Two options:

1. **Invite user** — admin console `https://console.tailscale.com/admin/users` → `Invite users` → `Invite external users` → email or copy invite link, role `Member`. They see all devices in your tailnet (subject to ACL).
2. **Share a node** — `Machines` → `desktop-e00r38i` → `...` → `Share` → their email. Only Owner/Admin can do this. The PC appears in their tailnet; access is limited to that node. Shared nodes are quarantined (inbound only), which is fine for Mark.

They still need the Mark APK and the token. Warn them the token grants control of the PC; rotate it after tests.

## Verification

```powershell
& 'C:\Program Files\Tailscale\tailscale.exe' status --verbose
& 'C:\Program Files\Tailscale\tailscale.exe' ping -c 3 100.116.134.55
Get-NetTCPConnection -LocalPort 8765 -State Listen
Get-Content jarvis\mark_server.log -Tail 20 -Encoding UTF8
```

From the phone: `toybox nc -z -w 5 100.94.240.85 8765` (must return 0).
