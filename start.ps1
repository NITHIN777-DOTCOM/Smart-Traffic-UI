# Start Smart Traffic on Windows: the model runs live on the three clips, the UI on port 8000.
#
#   powershell -ExecutionPolicy Bypass -File start.ps1
#   powershell -ExecutionPolicy Bypass -File start.ps1 -Port 8080 -Lan    # -Lan: other devices too
#
# Same package as the Pi. Python: .venv\ in this folder, else $env:SMART_TRAFFIC_PYTHON, else
# bridge\.venv\ (the development checkout). Runs in the background (log: run\server.log).
# Stop it with stop.ps1.
param([int]$Port = 8000, [switch]$Lan, [string]$Preset = "")

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
New-Item -ItemType Directory -Force (Join-Path $root "run") | Out-Null
$pidFile = Join-Path $root "run\server.pid"

$py = $null
foreach ($c in @($env:SMART_TRAFFIC_PYTHON, (Join-Path $root ".venv\Scripts\python.exe"), (Join-Path $root "bridge\.venv\Scripts\python.exe"))) {
    if ($c -and (Test-Path $c)) { $py = $c; break }
}
if (-not $py) { throw "No Python environment found: create .venv here (pip install -r requirements-pi.txt) or set SMART_TRAFFIC_PYTHON." }

if ((Test-Path $pidFile) -and (Get-Process -Id (Get-Content $pidFile) -ErrorAction SilentlyContinue)) {
    Write-Host "Smart Traffic is already running (PID $(Get-Content $pidFile)). Open http://localhost:$Port"
    exit 0
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use by another program. Close it or use -Port 8080."
}

$bindHost = if ($Lan) { "0.0.0.0" } else { "127.0.0.1" }
$serverArgs = @("bridge\server\run.py", "--host", $bindHost, "--port", "$Port")
if ($Preset) { $serverArgs += @("--preset", $Preset) }
$env:PYTHONDONTWRITEBYTECODE = "1"
Write-Host "Starting Smart Traffic (the model takes a minute to load)..."
$proc = Start-Process -FilePath $py -ArgumentList $serverArgs -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $root "run\server.log") -RedirectStandardError (Join-Path $root "run\server.err.log")
Set-Content -Path $pidFile -Value $proc.Id

$state = "down"
for ($i = 0; $i -lt 600; $i++) {
    if ($proc.HasExited) {
        Remove-Item $pidFile -ErrorAction SilentlyContinue
        Get-Content (Join-Path $root "run\server.err.log") -Tail 20 | Write-Host
        throw "Smart Traffic stopped while starting (see run\server.err.log)."
    }
    try { $state = (Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/live" -TimeoutSec 2).state } catch { $state = "down" }
    if ($state -eq "running") { break }
    if ($state -eq "error") { throw "The model failed to start (see run\server.err.log)." }
    Start-Sleep -Seconds 1
}
if ($state -ne "running") { throw "Smart Traffic did not become ready within 10 minutes (see run\server.err.log)." }

Write-Host ""
Write-Host "Smart Traffic is running."
Write-Host "  On this computer: http://localhost:$Port"
if ($Lan) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } | Select-Object -First 1).IPAddress
    if ($ip) { Write-Host "  From another device (same Wi-Fi): http://${ip}:$Port" }
}
Write-Host "Stop it with: powershell -ExecutionPolicy Bypass -File stop.ps1"
