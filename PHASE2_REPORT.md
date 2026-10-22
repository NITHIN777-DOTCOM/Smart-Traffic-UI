# Phase 2 report: pendrive package for a Raspberry Pi

Branch `feat/live-backend`, nothing pushed. Built on Phase 1 without refactoring it.

## What was built

| File | What it does |
|---|---|
| `start.sh` / `stop.sh` | Start the backend in the background (model live + UI on port 8000), wait until `/api/live` says running, print `http://localhost:8000` and the Pi's LAN address; stop it. Everything relative to the script's folder. |
| `start.ps1` / `stop.ps1` | The same for Windows, so the same package can be tested on the laptop. |
| `requirements-pi.txt` | 54 pinned libraries: exactly what the live server imports (traced from a real run) plus their dependencies. |
| `setup.sh` | Run once on the Pi: checks 64-bit OS and Python 3.11, copies the package to `~/SmartTraffic`, creates `.venv`, installs the libraries, checks they load. |
| `bridge/scripts/make_pendrive.ps1` | Builds `pendrive/SmartTraffic/` (in `.gitignore`). |
| `README_PI.md` | Plain instructions and troubleshooting. |

## Package

`pendrive/SmartTraffic/`: 810 MB, 174 files.

| Folder | Size | Contents |
|---|---|---|
| `media/model/` | 483 MB | The normalised clips the model reads (`north_blank`, `east`, `south`, `west`.mp4) |
| `videos/` | 314 MB | `approach_east/south/west.mp4`, what the browser plays (not the WhatsApp originals) |
| `engine/` | 12 MB | The model (48 files, checked against `ENGINE_SOURCE.md` at every start) |
| `dist/` | 1.7 MB | Production UI build (the dev-only stress option is not reachable) |
| `bridge/` | 0.2 MB | Code + configs (no `.venv`, `out`, tests, caches, dev docs) |
| root | | `start/stop/setup` scripts, `requirements-pi.txt`, `README_PI.md` |

## Test (steps 1-5, on the laptop, from inside `pendrive/SmartTraffic/`)

- Port 8000 free before; `make_pendrive.ps1` built the package in 45 s (UI build included).
- `start.ps1` from inside the package: healthy after 13 s. Code, model, config, UI and clips
  all came from the package (its own `bridge/out/` holds the trace). Python: the repo's venv via
  `SMART_TRAFFIC_PYTHON` (a package has no `.venv` until `setup.sh` makes one on the Pi).
- 150 s with the UI open in headless Chrome, every frame sampled:
  - **Decisions: 2 per minute**, on the 30 s clip cadence (0, 30.7, 60.3, 90.1, 120.1, 150.1 s);
    wall gaps 29.2-30.1 s (34.7 s for the gap containing the 5 s pause). **0 errors** (server and
    browser console).
  - **Smooth:** 0 over-limit moves in 108,315 vehicle-frame samples (largest 1.07x a normal
    frame), 0 road rebuilds, 0 clock re-syncs, nothing moved during 271 paused frames, pause /
    resume held at 01:18 for 5 s and continued from 01:18.
  - The only screen-space jump: frame 1, the page layout settling as the camera cards appear
    (the road moves under the vehicles; none moves along its road).
  - Laptop CPU: mean 97 % (the model plus the browser decoding three videos).
- `stop.ps1` freed port 8000. `start.sh` / `stop.sh` also ran under Git Bash from the package
  (healthy, "already running" on a second start, stopped cleanly).
- `bash -n` passes for every `.sh`; none has a CR byte; `.gitattributes` has `*.sh text eol=lf`.

## Choices made without asking

- **The model's clips are shipped too** (`media/model/`, 483 MB). The model reads the normalised
  clips (`bridge/out/videos` on the laptop), not `videos/approach_*.mp4`; using the browser clips
  would change its input and so its decisions. The package's own `bridge.yaml` sets
  `normalised_videos_dir: media/model`; the repo's config is unchanged.
- **No laptop paths in the package**: its `bridge.yaml` has `ppo_repo: ""` (only the laptop's
  model-copy tools read it), `ENGINE_SOURCE.md` names the source repo without the path, and
  `media_report.json` (laptop paths; read only by the offline replay tool) is left out. The build
  fails if any text file still contains a laptop path.
- **Scripts live at the repo root** as well as in the package, so the repo and the package start
  the same way. `start.sh` binds 0.0.0.0 (other devices on the Wi-Fi); `start.ps1` binds
  127.0.0.1 unless `-Lan`, to avoid a Windows firewall prompt on an unattended laptop.
- **Python lookup**: `.venv/` in the folder, else `SMART_TRAFFIC_PYTHON`, else `bridge/.venv`.
- **setup.sh** installs with `--only-binary=:all:` (nothing is compiled on the Pi), keeps the Pi
  OS's pip, refuses below 4 GB free, and updates an existing `~/SmartTraffic` in place (keeping
  its `.venv`, so a rerun after a dropped connection continues).
- **torch from PyPI** on the Pi (`torch==2.14.1`, the aarch64 wheel is CPU-only) instead of the
  laptop's `+cpu` index build of the same version. `colorama` is left out (Windows-only).
- **Health = `/api/live` state "running"**, waited for up to 10 minutes (model load on a Pi).
- `bridge/README.md`, `PROGRESS.md` and `bridge/requirements.txt` are dev documents and stay out
  of the package.

## Only checkable on a real Pi

- That `setup.sh` installs cleanly (checked instead: every pin has a cp311 manylinux aarch64 or
  pure wheel on PyPI, and a pip dry run for `manylinux_2_28_aarch64` / Python 3.11 resolves
  exactly the 54 pins; Bookworm's glibc 2.36 meets manylinux_2_28).
- Model load time, decisions per minute and frame dropping on a Pi CPU; browser smoothness when
  the Pi also decodes the three videos.
- `hostname -I`, the pendrive mount path, and Raspberry Pi OS Lite's libGL (setup.sh checks it).

## PPO repo

Not read or touched in Phase 2. Final `git status --porcelain`: (pending)
