# Build the Raspberry Pi package: pendrive/SmartTraffic/ (copy that folder to the pendrive).
#
#   powershell -ExecutionPolicy Bypass -File bridge\scripts\make_pendrive.ps1 [-SkipBuild] [-FullVideos] [-NoOffline]
#
# Contents: the production UI build (dist/, no dev-only stress option), engine/ (the model),
# bridge/ code + configs, setup/start/stop/doctor scripts (+ tools/), smarttraffic.conf, requirements-pi.txt
# and -compat.txt, README_PI.md, offline/ (see below, unless -NoOffline),
# videos/approach_{east,south,west}.mp4 (what the browser plays: lighter 480p copies unless
# -FullVideos) and media/model/ (the normalised clips the model reads, bridge/out/videos here).
# The model never reads videos/, so the lighter browser copies cannot change a decision. Never node_modules, .git,
# bridge/.venv, bridge/out, caches or tests. The package's own bridge.yaml points at media/model
# and has no path from this laptop; the build fails if any laptop path is left in a text file.
#
# offline/ is what lets setup.sh run with NO internet on a 64-bit Raspberry Pi: every library of
# requirements-pi.txt as a Python 3.11 aarch64 wheel, the uv binary and a standalone Python 3.11
# (bridge\scripts\fetch_offline.py downloads them once into bridge\out\offline_cache\). It stays on
# the pendrive: setup.sh installs from it and does not copy it to the SD card. -NoOffline leaves it out
# (setup.sh then needs internet).
#
# Raspberry Pi 5 check (bridge\scripts\check_pagesize.py) on offline/: the build FAILS if a library the
# live server loads (bridge\config\live_modules.txt + what those need) needs a library that is not
# there, if torch is a CUDA build (both make `import torch` fail on any Pi), or if a live-path library
# is not 16 KB aligned (it would not load on the Pi 5's default 16 KB-page kernel). -AllowPageSizeRisk
# turns only the alignment failure into a warning (the Pi 5 would then need kernel=kernel8.img).
param([switch]$SkipBuild, [switch]$FullVideos, [switch]$NoOffline, [switch]$AllowPageSizeRisk)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$out = Join-Path $root "pendrive\SmartTraffic"

function Need($path, $hint) {
    if (-not (Test-Path $path)) { throw "Missing $path`n$hint" }
}

# ---- inputs ------------------------------------------------------------------------------
$uiClips = "approach_east.mp4", "approach_south.mp4", "approach_west.mp4"
foreach ($c in $uiClips) { Need (Join-Path $root "videos\$c") "Put the three approach clips in videos\ (see README.md, Camera videos)." }
$modelClips = "north_blank.mp4", "east.mp4", "south.mp4", "west.mp4"   # media_report.json (laptop paths) is read only by run_replay.py
foreach ($c in $modelClips) { Need (Join-Path $root "bridge\out\videos\$c") "Make the model's clips first: bridge\.venv\Scripts\python bridge\scripts\prepare_media.py" }
Need (Join-Path $root "engine\ENGINE_SOURCE.md") "engine/ is missing (bridge\scripts\sync_engine.py)."

if (-not $SkipBuild) {
    Write-Host "[pendrive] npm run build (production UI)"
    Push-Location $root
    try { npm run build; if ($LASTEXITCODE -ne 0) { throw "npm run build failed" } } finally { Pop-Location }
}
Need (Join-Path $root "dist\index.html") "No UI build (npm run build)."

# ---- fresh folder ------------------------------------------------------------------------
if (Test-Path $out) {
    if (-not $out.StartsWith((Join-Path $root "pendrive"))) { throw "refusing to delete $out" }
    Remove-Item -Recurse -Force $out
}
New-Item -ItemType Directory -Force $out | Out-Null

function CopyTree($from, $to, [string[]]$excludeDirs = @(), [string[]]$excludeFiles = @()) {
    $src = Join-Path $root $from
    $dst = Join-Path $out $to
    $skip = @("__pycache__", ".pytest_cache", ".mypy_cache") + $excludeDirs
    Get-ChildItem $src -Recurse -File | Where-Object {
        $rel = $_.FullName.Substring($src.Length).TrimStart('\')
        $parts = $rel.Split('\')
        -not ($parts[0..($parts.Length - 2)] | Where-Object { $skip -contains $_ }) -and
        -not ($excludeFiles -contains $rel) -and $_.Extension -ne ".pyc"
    } | ForEach-Object {
        $rel = $_.FullName.Substring($src.Length).TrimStart('\')
        $target = Join-Path $dst $rel
        New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
        Copy-Item $_.FullName $target
    }
}

Write-Host "[pendrive] copying"
CopyTree "dist" "dist"
# Live-only package: drop the recorded replay outputs (timelines, observed metrics, run info). The Pi UI reads
# everything from the running model (/api/info, /api/live/evidence, /ws/decisions), so nothing saved
# can be shown. Only the map layout (map.json, nodes.json) stays.
# simulation_metrics.json stays: the Why PPO? panel shows it, labelled as SUMO simulation.
$recorded = Get-ChildItem (Join-Path $out "dist\data\nodes") -Recurse -File -Filter *.json -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -ne "simulation_metrics.json" }
foreach ($f in $recorded) { Remove-Item $f.FullName }
Write-Host ("[pendrive] removed {0} recorded result files from dist/data/nodes (live-only package)" -f @($recorded).Count)
CopyTree "engine" "engine"
# bridge/: code and configs only.
CopyTree "bridge" "bridge" -excludeDirs @(".venv", "out", "tests", "models") -excludeFiles @("README.md", "PROGRESS.md", "requirements.txt")
foreach ($f in "start.sh", "stop.sh", "doctor.sh", "start.ps1", "stop.ps1", "setup.sh", "smarttraffic.conf", "requirements-pi.txt", "requirements-pi-compat.txt", "README_PI.md") {
    Need (Join-Path $root $f) "missing $f in the repo"
    Copy-Item (Join-Path $root $f) (Join-Path $out $f)
}
CopyTree "tools" "tools"
New-Item -ItemType Directory -Force (Join-Path $out "videos"), (Join-Path $out "media\model") | Out-Null
# Browser copies: 480p H.264 at ~0.8 Mbit/s, same frames per second, timestamps and length (the
# feeds follow the shared clock), no audio. Cached in bridge/out/videos_lite/ until the source changes.
if ($FullVideos) {
    foreach ($c in $uiClips) { Copy-Item (Join-Path $root "videos\$c") (Join-Path $out "videos\$c") }
} else {
    $ffmpeg = & (Join-Path $root "bridge\.venv\Scripts\python.exe") -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ffmpeg)) { throw "ffmpeg not found (bridge venv, imageio-ffmpeg); use -FullVideos" }
    $cache = Join-Path $root "bridge\out\videos_lite"
    New-Item -ItemType Directory -Force $cache | Out-Null
    foreach ($c in $uiClips) {
        $src = Join-Path $root "videos\$c"
        $lite = Join-Path $cache $c
        if (-not (Test-Path $lite) -or (Get-Item $lite).LastWriteTime -lt (Get-Item $src).LastWriteTime) {
            Write-Host "[pendrive] lighter browser copy of $c (480p)"
            & $ffmpeg -hide_banner -loglevel error -y -i $src -map 0:v:0 -an -vf "scale=-2:480" -c:v libx264 -preset veryfast `
                -profile:v main -crf 27 -maxrate 900k -bufsize 1800k -pix_fmt yuv420p -fps_mode passthrough -movflags +faststart "$lite.tmp.mp4"
            if ($LASTEXITCODE -ne 0) { throw "ffmpeg failed on $c" }
            Move-Item -Force "$lite.tmp.mp4" $lite
        }
        Copy-Item $lite (Join-Path $out "videos\$c")
    }
}
foreach ($c in $modelClips) { Copy-Item (Join-Path $root "bridge\out\videos\$c") (Join-Path $out "media\model\$c") }

# ---- offline install files (aarch64, Python 3.11) -----------------------------------------
$offlineMB = 0
if (-not $NoOffline) {
    $venvPy = Join-Path $root "bridge\.venv\Scripts\python.exe"
    $cache = Join-Path $root "bridge\out\offline_cache"
    Write-Host "[pendrive] offline files (downloads on the first build)"
    & $venvPy (Join-Path $root "bridge\scripts\fetch_offline.py") $cache (Join-Path $root "requirements-pi.txt")
    if ($LASTEXITCODE -ne 0) { throw "fetch_offline.py failed (internet needed for the first build; or use -NoOffline)" }
    $offOut = Join-Path $out "offline"
    New-Item -ItemType Directory -Force $offOut | Out-Null
    Copy-Item (Join-Path $cache "wheels") (Join-Path $offOut "wheels") -Recurse
    Copy-Item (Join-Path $cache "uv-aarch64") $offOut
    Copy-Item (Join-Path $cache "python-3.11-aarch64.tar.gz") $offOut
    $offlineMB = (Get-ChildItem $offOut -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
}

# ---- package config: relative paths only --------------------------------------------------
$yamlPath = Join-Path $out "bridge\config\bridge.yaml"
$yaml = [IO.File]::ReadAllText($yamlPath)
$yaml = [regex]::Replace($yaml, '(?m)^ppo_repo:.*$', 'ppo_repo: ""   # not needed on the Pi: only the laptop tools that copy the model read it')
$yaml = [regex]::Replace($yaml, '(?m)^normalised_videos_dir:.*$', 'normalised_videos_dir: media/model')
[IO.File]::WriteAllText($yamlPath, $yaml)
$srcMd = Join-Path $out "engine\ENGINE_SOURCE.md"
$md = [IO.File]::ReadAllText($srcMd)
$md = [regex]::Replace($md, '(?m)^- Source repo: .*$', "- Source repo: Santhosh's Smart-Traffic-PPO repository")
[IO.File]::WriteAllText($srcMd, $md)

# No path from this laptop may be left in any text file.
$textExt = ".py", ".yaml", ".yml", ".json", ".md", ".sh", ".ps1", ".txt", ".csv", ".html", ".js", ".css", ".conf"
$leaks = Get-ChildItem $out -Recurse -File | Where-Object { $textExt -contains $_.Extension -and $_.FullName -notlike "*\offline\*" } |
    Select-String -Pattern ([regex]::Escape($env:USERPROFILE)), 'Users[\\/]+Juju' -List
if ($leaks) { $leaks | ForEach-Object { Write-Host "  $($_.Path):$($_.LineNumber)" }; throw "laptop paths left in the package (above)" }

# Shell scripts must keep LF line endings (FAT32 pendrive, bash on the Pi).
foreach ($f in Get-ChildItem $out -Recurse -Filter *.sh) {
    if ([IO.File]::ReadAllText($f.FullName).Contains("`r")) { throw "$($f.FullName) has CRLF line endings" }
}

# Every pinned library must be in the wheelhouse (name and version), or offline setup would silently need the internet.
if (-not $NoOffline) {
    $have = (Get-ChildItem (Join-Path $out "offline\wheels") -Filter *.whl).Name | ForEach-Object { ($_ -split '-')[0].ToLower().Replace('_','-') + '==' + ($_ -split '-')[1] }
    $missing = Get-Content (Join-Path $out "requirements-pi.txt") | Where-Object { $_ -match '^[A-Za-z0-9]' } | ForEach-Object {
        $n,$v = $_ -split '=='; $key = $n.ToLower().Replace('_','-') + '==' + $v.Trim()
        if ($have -notcontains $key) { $key }
    }
    if ($missing) { throw "not in offline/wheels: $($missing -join ', ')" }
}

# Raspberry Pi 5 check: 16 KB alignment, missing libraries and CUDA builds on the live path.
$pageCheckMsg = "skipped (-NoOffline: no wheelhouse to scan)"
if (-not $NoOffline) {
    $venvPy = Join-Path $root "bridge\.venv\Scripts\python.exe"
    $offOut = Join-Path $out "offline"
    Write-Host "[pendrive] Pi 5 page-size / library check (check_pagesize.py)"
    & $venvPy -I (Join-Path $root "bridge\scripts\check_pagesize.py") --live (Join-Path $root "bridge\config\live_modules.txt") `
        (Join-Path $offOut "wheels") (Join-Path $offOut "python-3.11-aarch64.tar.gz") (Join-Path $offOut "uv-aarch64")
    $rc = $LASTEXITCODE
    if ($rc -lt 0 -or $rc -gt 3) { throw "check_pagesize.py failed to run (exit $rc)" }
    if ($rc -band 2) {
        throw "Pi check FAILED: a library the live server loads needs a library that is not in the package, or torch is a CUDA build (list above). 'import torch' would fail on every Raspberry Pi. Fix requirements-pi.txt (torch/torchvision must be the +cpu builds) and rebuild."
    }
    if ($rc -band 1) {
        if (-not $AllowPageSizeRisk) {
            throw "Pi check FAILED: a library the live server loads is not 16 KB aligned (list above), so it cannot load on a Raspberry Pi 5 with its default kernel. Replace it with a 16 KB-aligned version, or rebuild with -AllowPageSizeRisk (the Pi 5 would then need kernel=kernel8.img; setup.sh offers to set it)."
        }
        Write-Warning "a live-path library is not 16 KB aligned (-AllowPageSizeRisk): a Pi 5 will need kernel=kernel8.img"
        $pageCheckMsg = "RISK ACCEPTED: live-path library not 16 KB aligned (-AllowPageSizeRisk)"
    } else {
        $pageCheckMsg = "OK: live path 16 KB aligned, every library present, torch CPU build"
    }
}

# ---- size ---------------------------------------------------------------------------------
$total = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ""
Write-Host "[pendrive] built $out"
foreach ($d in Get-ChildItem $out -Directory) {
    $s = (Get-ChildItem $d.FullName -Recurse -File | Measure-Object Length -Sum).Sum
    Write-Host ("  {0,-10} {1,8:N1} MB" -f $d.Name, ($s / 1MB))
}
Write-Host ("  total      {0,8:N1} MB ({1} files); without offline/: {2:N1} MB" -f ($total / 1MB), (Get-ChildItem $out -Recurse -File).Count, (($total / 1MB) - $offlineMB))
Write-Host "  Pi 5 check $pageCheckMsg"
