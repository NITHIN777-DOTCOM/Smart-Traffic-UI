# Stop Smart Traffic (started with start.ps1).
$root = $PSScriptRoot
$pidFile = Join-Path $root "run\server.pid"
if (-not (Test-Path $pidFile)) { Write-Host "Smart Traffic is not running."; exit 0 }
$serverPid = [int](Get-Content $pidFile)
if (Get-Process -Id $serverPid -ErrorAction SilentlyContinue) {
    & taskkill /PID $serverPid /T /F | Out-Null
    Write-Host "Smart Traffic stopped."
} else {
    Write-Host "Smart Traffic was not running."
}
Remove-Item $pidFile -ErrorAction SilentlyContinue
