# Regenerate everything the UI shows from scratch: replay all three modes, then convert.
#
#   cd bridge
#   powershell -ExecutionPolicy Bypass -File run_all.ps1              # deployment manifest default
#   powershell -ExecutionPolicy Bypass -File run_all.ps1 -Scenario normal
#
# Needs the venv (requirements.txt) and the normalised clips (scripts/prepare_media.py).
# The PPO repo must be at bridge.yaml's ppo_commit with a clean `git status`; both are checked.
# About 1 h on this laptop's CPU (the three replays run one after the other, ~18-20 min each).
param([string]$Scenario = "")

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$env:PYTHONDONTWRITEBYTECODE = "1"
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$ppoRun = "out\ppo_$stamp"
$lqfRun = "out\lqf_$stamp"
$rrRun = "out\round_robin_$stamp"

$ppoArgs = @("runner\run_replay.py", "--mode", "ppo", "--out", $ppoRun, "--label", "run_all")
if ($Scenario) { $ppoArgs += @("--scenario", $Scenario) }
& $py @ppoArgs
if ($LASTEXITCODE -ne 0) { throw "PPO replay failed ($LASTEXITCODE)" }

& $py runner\run_replay.py --mode lqf --out $lqfRun --label run_all
if ($LASTEXITCODE -ne 0) { throw "LQF replay failed ($LASTEXITCODE)" }

& $py runner\run_replay.py --mode round_robin --out $rrRun --label run_all
if ($LASTEXITCODE -ne 0) { throw "round-robin replay failed ($LASTEXITCODE)" }

& $py convert.py --ppo-run $ppoRun --lqf-run $lqfRun --rr-run $rrRun
if ($LASTEXITCODE -ne 0) { throw "convert failed ($LASTEXITCODE)" }
Write-Host "[run_all] done: $ppoRun + $lqfRun + $rrRun -> ..\public\data\nodes\<node_id>"
