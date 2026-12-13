$log = 'C:\Users\Robert\Documents\Проект по умолчанию\jarvis\fix_tailscale_firewall_result.txt'
try {
    New-NetFirewallRule -DisplayName 'Mark Server 8765' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -Profile Any -ErrorAction Stop | Out-Null
    "OK: inbound allow rule for TCP 8765 added" | Out-File -FilePath $log -Encoding utf8
} catch {
    "ERROR: $($_.Exception.Message)" | Out-File -FilePath $log -Encoding utf8
}
Get-NetFirewallRule -DisplayName 'Mark Server 8765' -ErrorAction SilentlyContinue |
    Select-Object DisplayName, Enabled, Direction, Action, Profile |
    Out-File -FilePath $log -Append -Encoding utf8
