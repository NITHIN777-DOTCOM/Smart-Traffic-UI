# Start the live backend: the 3 clips through engine/'s model in real time, plus the UI.
#
#   powershell -ExecutionPolicy Bypass -File bridge\run_live.ps1                 # PPO at start-up
#   powershell -ExecutionPolicy Bypass -File bridge\run_live.ps1 -Mode round_robin -Port 8000
#
# Then open http://127.0.0.1:8000/ (the backend serves the built UI, data, clips and API).
# Builds the UI first when dist/ is missing or older than src/ (needs npm), and checks engine/
# against engine/ENGINE_SOURCE.md. Needs the venv (requirements.txt) and the normalised clips
# (scripts/prepare_media.py). Ctrl+C stops it. The live trace goes to bridge/out/live_<timestamp>/.
param([string]$Mode = "ppo", [int]$Port = 8000, [string]$HostName = "127.0.0.1", [switch]$NoBuild)

$ErrorActionPreference = "Stop"
$bridge = $PSScriptRoot
$root = Split-Path $bridge -Parent
$py = Join-Path $bridge ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "No venv at $py (py -3.11 -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt)" }
$env:PYTHONDONTWRITEBYTECODE = "1"

if (-not $NoBuild) {
    $index = Join-Path $root "dist\index.html"
    $stale = -not (Test-Path $index)
    if (-not $stale) {
        $built = (Get-Item $index).LastWriteTime
        $newer = Get-ChildItem (Join-Path $root "src"), (Join-Path $root "public\data") -Recurse -File |
            Where-Object { $_.LastWriteTime -gt $built } | Select-Object -First 1
        $stale = $null -ne $newer
    }
    if ($stale) {
        Write-Host "[run_live] building the UI (npm run build)"
        Push-Location $root
        try {
            if (-not (Test-Path "node_modules")) { npm ci; if ($LASTEXITCODE -ne 0) { throw "npm ci failed" } }
            npm run build
            if ($LASTEXITCODE -ne 0) { throw "UI build failed ($LASTEXITCODE)" }
        } finally { Pop-Location }
    }
}

Set-Location $bridge
& $py scripts\sync_engine.py --check
if ($LASTEXITCODE -ne 0) { throw "engine/ check failed" }
Write-Host "[run_live] starting the backend: http://${HostName}:${Port}/ (Ctrl+C to stop)"
& $py server\run.py --host $HostName --port $Port --mode $Mode
exit $LASTEXITCODE
