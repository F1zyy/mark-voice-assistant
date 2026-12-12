#Requires -RunAsAdministrator
$ErrorActionPreference = 'Continue'
$setup = 'C:\Users\Robert\AppData\Local\Temp\opencode\tailscale-setup.exe'
$result = 'C:\Users\Robert\Documents\Проект по умолчанию\jarvis\tailscale-install-result.txt'
$lines = @()

Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'tailscale-setup*' } | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $lines += "killed PID $($_.ProcessId)" }
    catch { $lines += "could not kill PID $($_.ProcessId): $_" }
}
Start-Sleep -Seconds 2

if (-not (Test-Path $setup)) {
    $lines += "installer missing: $setup"
} else {
    try {
        $proc = Start-Process -FilePath $setup -PassThru -ErrorAction Stop
        $lines += "started installer PID $($proc.Id), waiting up to 10 minutes"
        if (-not $proc.WaitForExit(600000)) {
            $lines += "installer still running after 10 minutes"
        } else {
            $lines += "installer exit code: $($proc.ExitCode)"
        }
    } catch {
        $lines += "start failed: $_"
    }
}

$lines += "tailscale.exe exists: $(Test-Path 'C:\Program Files\Tailscale\tailscale.exe')"
$lines | Set-Content -Path $result -Encoding UTF8
