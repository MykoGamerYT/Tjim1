$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$Cloudflared = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
$Port = 8765

Write-Host ""
Write-Host "TJIM1 - PUBLIC ACCESS STARTUP" -ForegroundColor Cyan
Write-Host "Visitors only need a web browser. This PC hosts the AI engine." -ForegroundColor Gray

if (-not (Test-Path -LiteralPath $Python)) { throw "Tjim1 Python environment not found: $Python" }
if (-not (Test-Path -LiteralPath $Cloudflared)) { throw "cloudflared was not found at: $Cloudflared" }

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $listener) {
    Write-Host "Starting the local MusicGen engine. Model loading can take a little time..." -ForegroundColor Yellow
    $engineOut = Join-Path $env:TEMP "tjim1-public-engine.out.log"
    $engineErr = Join-Path $env:TEMP "tjim1-public-engine.err.log"
    Remove-Item $engineOut, $engineErr -Force -ErrorAction SilentlyContinue
    $engine = Start-Process -FilePath $Python -ArgumentList @("-u", "app.py") -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $engineOut -RedirectStandardError $engineErr -PassThru

    $ready = $false
    $deadline = (Get-Date).AddMinutes(5)
    while ((Get-Date) -lt $deadline) {
        if ($engine.HasExited) {
            $details = if (Test-Path $engineErr) { Get-Content $engineErr -Tail 30 | Out-String } else { "" }
            throw "Tjim1 engine exited during startup. $details"
        }
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 2
            if ($health.ok -and $health.loaded) { $ready = $true; break }
        } catch { }
        Start-Sleep -Seconds 2
    }
    if (-not $ready) { throw "The Tjim1 engine did not become ready within five minutes. Check the engine log in $env:TEMP." }
} else {
    Write-Host "Tjim1 is already listening on port $Port." -ForegroundColor Green
}

# Stop an older Quick Tunnel for this exact local service.
$oldTunnels = Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine.Contains("--url http://127.0.0.1:$Port") }
foreach ($old in $oldTunnels) { Stop-Process -Id $old.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 700

$logDir = Join-Path $env:LOCALAPPDATA "Tjim1"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$outLog = Join-Path $logDir "cloudflared.out.log"
$errLog = Join-Path $logDir "cloudflared.err.log"
Remove-Item $outLog, $errLog -Force -ErrorAction SilentlyContinue

Write-Host "Starting the encrypted Cloudflare connection..." -ForegroundColor Yellow
$tunnel = Start-Process -FilePath $Cloudflared -ArgumentList @("tunnel", "--url", "http://127.0.0.1:$Port", "--no-autoupdate") -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
Set-Content -LiteralPath (Join-Path $logDir "cloudflared.pid") -Value $tunnel.Id -Encoding ascii

$publicUrl = $null
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    if ($tunnel.HasExited) {
        $details = @()
        if (Test-Path $outLog) { $details += Get-Content $outLog -Tail 20 }
        if (Test-Path $errLog) { $details += Get-Content $errLog -Tail 20 }
        throw ("Cloudflare Tunnel stopped unexpectedly. " + ($details -join [Environment]::NewLine))
    }
    $logText = ""
    if (Test-Path $outLog) { $logText += (Get-Content -LiteralPath $outLog -Raw -ErrorAction SilentlyContinue) }
    if (Test-Path $errLog) { $logText += (Get-Content -LiteralPath $errLog -Raw -ErrorAction SilentlyContinue) }
    $match = [regex]::Match($logText, "https://[a-z0-9-]+\.trycloudflare\.com", "IgnoreCase")
    if ($match.Success) { $publicUrl = $match.Value; break }
    Start-Sleep -Seconds 1
}
if (-not $publicUrl) {
    Stop-Process -Id $tunnel.Id -Force -ErrorAction SilentlyContinue
    throw "Cloudflare did not provide a public URL within 60 seconds. Check $outLog and $errLog."
}

$config = @{ api = $publicUrl; updated_at = (Get-Date).ToUniversalTime().ToString("o") } | ConvertTo-Json
$configPath = Join-Path $Root "api-config.json"
[IO.File]::WriteAllText($configPath, $config, [Text.UTF8Encoding]::new($false))

Write-Host "Public API address: $publicUrl" -ForegroundColor Green
Write-Host "Updating the GitHub Pages connection configuration..." -ForegroundColor Yellow
Push-Location $Root
try {
    git add -- api-config.json
    if ($LASTEXITCODE -ne 0) { throw "git add failed." }
    git diff --cached --quiet -- api-config.json
    if ($LASTEXITCODE -ne 0) {
        git commit --only -m "Update public Tjim1 endpoint" -- api-config.json
        if ($LASTEXITCODE -ne 0) { throw "Could not commit the public endpoint configuration." }
    }
    git push origin main
    if ($LASTEXITCODE -ne 0) { throw "Could not push the public endpoint configuration to GitHub." }
} finally { Pop-Location }

Write-Host ""
Write-Host "Tjim1 is reachable from the Internet through this public address:" -ForegroundColor Green
Write-Host $publicUrl -ForegroundColor Cyan
Write-Host ""
Write-Host "GitHub Pages address visitors can keep using:" -ForegroundColor Green
Write-Host "https://mykogameryt.github.io/Tjim1/"
Write-Host ""
Write-Host "Keep this PC turned on and connected to the Internet."
Write-Host "The Cloudflare connector is running in the background."
Write-Host "A new Quick Tunnel address is created next time this script is run; the script updates GitHub automatically."
Write-Host "This exposes the Tjim1 web app only, not the Windows desktop or other files."
