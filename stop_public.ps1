$ErrorActionPreference = "Stop"
$logDir = Join-Path $env:LOCALAPPDATA "Tjim1"
$pidFile = Join-Path $logDir "cloudflared.pid"
if (-not (Test-Path $pidFile)) {
    Write-Host "No Tjim1 public tunnel PID file was found."
    return
}
$pidValue = (Get-Content $pidFile -Raw).Trim()
if ($pidValue -match "^\d+$") {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$pidValue" -ErrorAction SilentlyContinue
    if ($proc -and $proc.Name -eq "cloudflared.exe" -and $proc.CommandLine -and $proc.CommandLine.Contains("127.0.0.1:8765")) {
        Stop-Process -Id ([int]$pidValue) -Force
        Write-Host "Tjim1 public tunnel stopped. Visitors can no longer reach the host."
    } else {
        Write-Host "The saved tunnel process is no longer running."
    }
}
Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
