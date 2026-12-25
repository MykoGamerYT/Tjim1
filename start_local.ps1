$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Write-Host ""
Write-Host "TJIM1 MUSIC AI - PRIVATE LOCAL ENGINE" -ForegroundColor Cyan
$py = Get-Command py -ErrorAction SilentlyContinue
if (-not $py) { throw "Python Launcher not found. Install Python 3.10 64-bit." }
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.10 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Python 3.10 is required." }
}
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed" }
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }
Write-Host ""
Write-Host "Starting Tjim1 engine on http://127.0.0.1:8765/" -ForegroundColor Green
Write-Host "Users must create an account or log in before accessing music generation."
Start-Process -FilePath $python -ArgumentList "app.py" -WorkingDirectory $PSScriptRoot
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:8765/"
Write-Host "Keep the engine process running while Tjim1 is online." -ForegroundColor Cyan
