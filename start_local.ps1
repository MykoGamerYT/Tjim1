$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Write-Host ""
Write-Host "TJIM1 MUSIC AI - LOCAL NVIDIA GPU ENGINE" -ForegroundColor Cyan
if (-not (Test-Path $python)) {
    throw "Tjim1 Python environment not found at $python. Restore the project environment before starting; this script will not replace it."
}
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
    Write-Host "Tjim1 is already listening on port 8765 (PID $($listener.OwningProcess))." -ForegroundColor Green
    Start-Process "https://mykogameryt.github.io/Tjim1/"
    return
}
Write-Host "Starting MusicGen. GPU/model loading details will appear below." -ForegroundColor Yellow
Write-Host "Keep this PowerShell window open while using Tjim1." -ForegroundColor Cyan
Start-Process "https://mykogameryt.github.io/Tjim1/"
& $python -u app.py
if ($LASTEXITCODE -ne 0) { throw "Tjim1 stopped with exit code $LASTEXITCODE." }
