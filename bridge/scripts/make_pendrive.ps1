# Build the Raspberry Pi package: pendrive/SmartTraffic/ (copy that folder to the pendrive).
#
#   powershell -ExecutionPolicy Bypass -File bridge\scripts\make_pendrive.ps1 [-SkipBuild] [-FullVideos]
#
# Contents: the production UI build (dist/, no dev-only stress option), engine/ (the model),
# bridge/ code + configs, start/stop/setup scripts, requirements-pi.txt, README_PI.md,
# videos/approach_{east,south,west}.mp4 (what the browser plays: lighter 480p copies unless
# -FullVideos) and media/model/ (the normalised clips the model reads, bridge/out/videos here).
# The model never reads videos/, so the lighter browser copies cannot change a decision. Never node_modules, .git,
# bridge/.venv, bridge/out, caches or tests. The package's own bridge.yaml points at media/model
# and has no path from this laptop; the build fails if any laptop path is left in a text file.
param([switch]$SkipBuild, [switch]$FullVideos)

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
CopyTree "engine" "engine"
# bridge/: code and configs only.
CopyTree "bridge" "bridge" -excludeDirs @(".venv", "out", "tests", "models") -excludeFiles @("README.md", "PROGRESS.md", "requirements.txt")
foreach ($f in "start.sh", "stop.sh", "start.ps1", "stop.ps1", "setup.sh", "requirements-pi.txt", "README_PI.md") {
    Need (Join-Path $root $f) "missing $f in the repo"
    Copy-Item (Join-Path $root $f) (Join-Path $out $f)
}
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
$textExt = ".py", ".yaml", ".yml", ".json", ".md", ".sh", ".ps1", ".txt", ".csv", ".html", ".js", ".css"
$leaks = Get-ChildItem $out -Recurse -File | Where-Object { $textExt -contains $_.Extension } |
    Select-String -Pattern ([regex]::Escape($env:USERPROFILE)), 'Users[\\/]+Juju' -List
if ($leaks) { $leaks | ForEach-Object { Write-Host "  $($_.Path):$($_.LineNumber)" }; throw "laptop paths left in the package (above)" }

# Shell scripts must keep LF line endings (FAT32 pendrive, bash on the Pi).
foreach ($f in Get-ChildItem $out -Recurse -Filter *.sh) {
    if ([IO.File]::ReadAllText($f.FullName).Contains("`r")) { throw "$($f.FullName) has CRLF line endings" }
}

# ---- size ---------------------------------------------------------------------------------
$total = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ""
Write-Host "[pendrive] built $out"
foreach ($d in Get-ChildItem $out -Directory) {
    $s = (Get-ChildItem $d.FullName -Recurse -File | Measure-Object Length -Sum).Sum
    Write-Host ("  {0,-10} {1,8:N1} MB" -f $d.Name, ($s / 1MB))
}
Write-Host ("  total      {0,8:N1} MB ({1} files)" -f ($total / 1MB), (Get-ChildItem $out -Recurse -File).Count)
