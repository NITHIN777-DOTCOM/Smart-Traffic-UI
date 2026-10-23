# Phase 2 report: pendrive package for a Raspberry Pi

Branch `feat/live-backend`, nothing pushed. Built on Phase 1 without refactoring it. All six
steps are done and committed; the package is `pendrive/SmartTraffic/` (in `.gitignore`).

## What was built

| File | What it does |
|---|---|
| `start.sh` / `stop.sh` | Start the backend in the background (model live + UI on port 8000, all interfaces), wait until `/api/live` says running, print `http://localhost:8000` and the Pi's address for other devices; stop it. Everything relative to the script's folder; refuses if the port is taken; passes `--preset pi` on ARM. |
| `start.ps1` / `stop.ps1` | The same on Windows, to test the same package on the laptop. |
| `requirements-pi.txt` | 59 pinned libraries: exactly what the live server imports (traced from a real run) plus their dependencies, and scikit-learn (see Follow-up). |
| `setup.sh` | Run once on the Pi: checks 64-bit OS, Python 3.11, venv and 4 GB free; copies the package to `~/SmartTraffic`; creates `.venv`; installs the libraries; checks they load. |
| `bridge/scripts/make_pendrive.ps1` | Builds the package (production UI build included), prints its size. |
| `README_PI.md` | Plain steps and troubleshooting. |
| `bridge/scripts/compare_decisions.py` | Do two runs make the same decisions? (used for the Pi preset) |
| `pipeline.PRESETS`, `--preset` | Performance presets for `run_replay.py` and the server (see step 6). |

## Package: 597 MB, 175 files

| Folder | Size | Contents |
|---|---|---|
| `media/model/` | 483 MB | The normalised clips the model reads (`north_blank`, `east`, `south`, `west`.mp4) |
| `videos/` | 100 MB | `approach_east/south/west.mp4` for the browser, as 480p copies (the originals are 329 MB) |
| `engine/` | 12 MB | The model (48 files, checked against `ENGINE_SOURCE.md` at every start) |
| `dist/` | 1.7 MB | Production UI build (the dev-only stress option is unreachable) |
| `bridge/` | 0.2 MB | Code + configs only (no `.venv`, `out`, tests, caches, dev docs) |
| root | | `setup.sh`, `start/stop` `.sh` + `.ps1`, `requirements-pi.txt`, `README_PI.md` |

Two video folders, on purpose: `media/model/` holds the clips the model reads (full quality;
its decisions depend on them), `videos/` holds lighter copies of the same scenes only for the
browser to play. The browser copies never reach the model.

No laptop path is left in any text file (the build checks and fails otherwise); every `.sh`
has LF endings (checked by the build, `bash -n` passes; `.gitattributes`: `*.sh text eol=lf`).

## Test result (final package, on the laptop, from inside `pendrive/SmartTraffic/`)

`make_pendrive.ps1`, then `start.ps1 -Preset pi` from inside the package (port 8000 free
before): healthy in 14 s, everything read from the package (engine, config, `media/model`,
UI, clips; the trace went to the package's own `bridge/out/`). 150 s with the UI open in
headless Chrome, every animation frame sampled, one pause/resume:

- **Decisions: 2 per minute**, on the 30 s clip cadence (0, 31.5, 60.7, 90.2, 120.5, 150.4 s;
  wall gaps 28.4-31.2 s, 34.3 s for the gap with the 5 s pause).
- **Errors: 0** (server: `errors: 0`, no decision errors; browser console: empty).
- **Smoothness:** 0 over-limit moves in 123,208 vehicle-frame samples (largest 0.98x a normal
  frame's distance), 0 road rebuilds, 0 clock re-syncs, 0 screen jumps, nothing moved during
  259 paused frames; pause held at 01:18 for 5 s and resumed from there.
- Laptop CPU during the test: mean 97 % (the model plus the browser decoding three videos).
- `stop.ps1` stopped it and freed the port. The first package build (720p clips) gave the same
  result: 2 decisions/min, 0 errors, 0 over-limit moves in 108,315 samples.
- `start.sh` / `stop.sh` were also run under Git Bash from inside the package: healthy start,
  "already running" on a second start, clean stop. This found one bug, fixed: `hostname -I`
  (absent there) ended the script under `set -e -o pipefail` after a healthy start.

## Step 6: Pi performance

**Pi preset: no lighter model setting kept the decisions, so `pi` changes nothing.** Each
candidate was run on the same first 120 s (PPO, 4 decisions) and compared with the default
(`compare_decisions.py` against the recorded default run):

| Setting | Decisions the same | First difference |
|---|---|---|
| Frame stride 10 (default 5) | 2 of 4 | t = 60 s: kept EW-protected instead of switching to NS-protected |
| Detector input 480 (default 640) | 0 of 4 | t = 0 s: kept EW-protected instead of NS-protected |
| Detector input 320 | 1 of 4 | t = 0 s; at 90 s the governor also overrode the model |

The input-size setting is implemented from `bridge/` (a YOLO subclass passed through the
adapter's `vehicle_model_factory`), so it can be enabled later if different decisions are
acceptable on the Pi: add it to `PRESETS["pi"]` in `bridge/pipeline.py`. The NCNN export was
not tried: it needs extra export packages, and NCNN computes differently, so decisions would
almost certainly differ too. On the Pi the slower CPU is absorbed by the live loop's existing
frame dropping (decisions stay every 30 s; fewer observations between them).

**Lighter browser clips: done.** `make_pendrive.ps1` makes 480p H.264 copies (~0.8 Mbit/s, no
audio) with the same frame rate, frame count and length as the originals (17982 / 17928 /
17782 frames), cached in `bridge/out/videos_lite/`; `-FullVideos` ships the originals. The model
reads only `media/model/`, so the browser copies cannot change a decision.

## Choices made without asking

- **The model's clips are shipped too** (`media/model/`, 483 MB; approved after review). The model reads the
  normalised clips (`bridge/out/videos` on the laptop), not `videos/approach_*.mp4`; feeding it
  the browser clips would change its input and decisions. The package's `bridge.yaml` sets
  `normalised_videos_dir: media/model`; the repo's config is unchanged.
- **No laptop paths in the package**: its `bridge.yaml` has `ppo_repo: ""` (only the laptop's
  model-copy tools use it), `ENGINE_SOURCE.md` names the source repo without its path, and
  `media_report.json` (laptop paths; read only by the offline replay tool) is left out.
- **Scripts at the repo root** as well, so the repo and the package start the same way.
  `start.sh` listens on all interfaces (other devices on the Wi-Fi); `start.ps1` only on
  127.0.0.1 unless `-Lan`, to avoid a Windows firewall prompt on the unattended laptop.
- **Python lookup** in the start scripts: `.venv/` in the folder, else `SMART_TRAFFIC_PYTHON`,
  else `bridge/.venv`. The laptop test used `SMART_TRAFFIC_PYTHON` = the repo's venv (the package
  has no `.venv` until `setup.sh` makes one on the Pi).
- **setup.sh** installs with `--only-binary=:all:` (nothing compiled on the Pi), keeps the Pi
  OS's pip, refuses below 4 GB free, updates an existing `~/SmartTraffic` in place keeping its
  `.venv` (a rerun after a dropped connection continues). It does not run `sudo`; for a missing
  `python3-venv` or `libgl1` (Pi OS Lite) it prints the `apt` command to run.
- **torch from PyPI** (`torch==2.14.1`; its aarch64 wheel is the CPU build) instead of the
  laptop's `+cpu` index build of the same version. `colorama` left out (Windows-only).
- **Health = `/api/live` state "running"**, waited for up to 10 minutes (model load on a Pi).
- **480p for the browser clips** (rather than 720p at a lower bitrate): a Pi 5 has no H.264
  hardware decoder, so its browser decodes three clips in software; 480p is ~45 % of the pixels.
- `bridge/README.md`, `PROGRESS.md` and `bridge/requirements.txt` stay out of the package.
- **Port 8000 already in use** makes `start.sh` stop with a message (suggesting `PORT=8080`)
  rather than pick another port by itself.

## Only checkable on a real Pi

- `setup.sh` end to end. Checked instead: every pin has a cp311 manylinux aarch64 or pure-Python
  wheel on PyPI, and a pip dry run for `manylinux_2_28_aarch64` / Python 3.11 resolves exactly
  the pins (59 since the follow-up; Bookworm's glibc 2.36 meets manylinux_2_28). Download is about 1 GB.
- Model load time, perception rate and decision timing on the Pi CPU (the laptop managed
  1.3-1.4 observations per second with the UI open; the Pi will manage fewer, so expect later
  decisions when a step runs long, like the 2.9 s late one seen on the laptop in Phase 1).
- Browser smoothness when the Pi itself also decodes the three videos (the README recommends
  opening the UI from another device on the Wi-Fi).
- `hostname -I` output, the pendrive's mount path, and libGL on Raspberry Pi OS Lite.

## Follow-up after review (2026-10-23)

- **`media/model/` approved**: the package keeps both video folders (see Package above).
- **scikit-learn pinned** (`scikit-learn==1.9.1`, the laptop venv's version, plus joblib,
  threadpoolctl, narwhals, cloudpickle; 59 pins). The engine's lane fit tries it first and
  falls back to scipy without it; it did not load in the traced run, so it is pinned to keep
  the Pi on the laptop's code path whenever that fit runs. A pip dry run for Python 3.11 /
  aarch64 (manylinux up to glibc 2.36) resolves exactly the 59 pins; scikit-learn comes from
  its `cp311 manylinux_2_28_aarch64` wheel.
- **README_PI.md and start.sh** no longer claim lighter settings on the Pi: the `pi` preset is
  the default, so the Pi may be slower; opening the UI from another device helps.
- **Re-test** (rebuilt package, `start.ps1` from inside it, port 8000 free before): healthy in
  11 s; decisions at 0, 30.2, 60.5, 91.0, 121.1 s; `errors: 0`, empty error log; the UI page,
  its assets and the three clips load; `stop.ps1` freed the port. A second start ran 10 min
  (past the clip's loop point): 21 decisions, `errors: 0`.

## PPO repo

Not read or touched in Phase 2. Final `git status --porcelain`: **empty** (HEAD still `dfd7c5e`).
