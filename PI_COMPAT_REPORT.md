# Pi compatibility report

Branch `feat/pi-robust` (from `feat/live-backend`), nothing pushed. Goal: `bash setup.sh` then
`bash start.sh` work first time on any 64-bit Raspberry Pi OS (Bullseye/Bookworm/Trixie, Desktop
or Lite, any system Python) and on any 64-bit Linux PC, with the same decisions as the laptop.

## What went wrong on the Pi, and the fix

| Failure | Cause | Fix |
|---|---|---|
| Stopped at "Python 3.11 not found" | `setup.sh` needed system Python 3.11; Trixie has 3.13 and no 3.11 in apt | The system Python is no longer used. `uv` supplies a standalone Python 3.11, offline from the pendrive or from the internet |
| Stopped at "4 GB free" | Fixed 4 GB requirement; the card had 3.6 GB | The need is computed (about 2.55 GB with the package copy; the libraries unpack to 1.33 GB) |
| No internet | Setup needed downloads | `offline/` on the pendrive: Python, uv and all 57 wheels. Internet is only a fallback |
| NodeSource apt warning | Not related to the package | apt is used only if an import shows a missing system library; its warnings are ignored |

## Package size

| | Size |
|---|---|
| With `offline/` (default) | **1,243.1 MB**, 239 files |
| Without it (`make_pendrive.ps1 -NoOffline`) | **596.7 MB**, 180 files |
| `offline/` itself | **646.4 MB**: wheels 577 MB (57 wheels, aarch64 + cp311), uv 43 MB, Python 3.11 31 MB |

The first build downloads the offline files (about 650 MB) into `bridge/out/offline_cache/`
(ignored by git); later builds reuse them. `offline/` is never copied to the SD card.

## What was tested, where

| Test | Where | Result |
|---|---|---|
| Wheels-only resolution of `requirements-pi-compat.txt` (`pip install --dry-run --only-binary=:all:`, manylinux_2_28 + manylinux2014 + linux) | cp310, cp311, cp312, cp313 x aarch64, x86_64 (8 runs) | All resolve to wheels, no source builds. Examples: cp310 gets numpy 2.2.6, scipy 1.15.3, scikit-learn 1.7.2, ultralytics 8.4.118; cp313 gets scipy 1.18.1, scikit-learn 1.9.1, ultralytics 8.4.185; torch 2.14.1 on all |
| Every exact pin as a cp311 aarch64 wheel | `make_pendrive.ps1` (fails the build if one is missing) | 57 of 57 present |
| Backend tests | Laptop, Windows 11, Python 3.11.9 | 25 passed |
| **Decisions with headless OpenCV** | Laptop, first 120 s replay vs the recorded engine run (`compare_decisions.py`) | **SAME**, 4 of 4. The bundled FFmpeg decoder DLL is byte-identical between `opencv-python` and `-headless` (same 5.0.0.93) |
| **Live run without polars** (`import polars` made to raise) | Laptop, package folder, `start.ps1` | Ran, decisions made, 0 errors, so the live path never needs polars |
| Final package, `start.ps1` from inside `pendrive/SmartTraffic`, 127.0.0.1 only, 2 min | Laptop | Decision every 30 s (clip time 84 s to 205 s, 3 to 7 decisions), 0 errors, UI 200, browser clip range request 206, port 8000 free after `stop.ps1` |
| **Full `setup.sh` online route** | WSL Ubuntu 24.04, x86_64, system Python 3.12.3, package on an NTFS mount | Completed: uv fetched Python 3.11.16, exact pins, torch 2.14.1+cpu, import check, 10 s self-test. Found and fixed two bugs (PyTorch CPU index; uv index strategy) |
| `start.sh` 150 s on that install | same | Decision every 30 s, 0 errors; `stop.sh` leaves no process, port free; `doctor.sh` output correct |
| `setup.sh` run again | same | "existing environment is complete and up to date: kept" |
| **Offline route mechanics** | WSL, x86_64 stand-ins for the offline files (the aarch64 check changed in a scratch copy), no network (`unshare -rn`) | Completed with no network: Python unpacked, venv, wheels from `offline/`, exact pins, self-test. `offline/` not copied to the destination |
| No internet and no offline files | WSL, no network | Stops with the Wi-Fi/`nmcli` instructions |
| Only 50 MB free | WSL, 50 MB tmpfs | Stops with the free-space fixes |
| Busy port 8000 | Git Bash and WSL | Names the user (`python3 (process 1101)`), takes 8001 |
| Ctrl+C (SIGINT) and `stop.sh`, with a stub server that starts a child | WSL | Both stop the server and its child: 0 processes left, pid file removed |
| Missing `.venv`; running with `sh` | WSL | "Run bash setup.sh first"; "Please run this with bash" |
| 16 KB page-size detection logic | Unit check | Hint shown for a crash or "page size" text when the page size is above 4 KB; not shown otherwise |
| `bash -n` on all `.sh`, LF endings, shellcheck 0.11.0 | Laptop | All clean; shellcheck notes only unused-variable infos |

Skipped as you asked: Python 3.10/3.12/3.13 test venvs, Docker/QEMU arm64, an x86_64 wheelhouse.
The Linux tests used the WSL Ubuntu that was already installed; nothing was installed in it
except what setup.sh itself builds under its own home folder (removed afterwards).

## What is guaranteed (by construction and by the tests above)

- The two steps are exactly `bash setup.sh` then `bash start.sh`; no other tool or flag.
- The system Python is never used on the main path, so Trixie's 3.13 is irrelevant.
- The libraries are the exact pins of `requirements-pi.txt` (same as the laptop, except
  opencv-python-headless and no polars, both shown not to change decisions).
- `.venv` is replaced only by a new environment that imported every library; a failed or
  interrupted run leaves the old one in place.
- `engine/` is untouched. A search of `bridge/` and `engine/` found none of the 3.11+-only features (tomllib, StrEnum,
  ExceptionGroup, TaskGroup, except*, Self...). The code was NOT run on Python 3.10/3.12/3.13 (skipped by request);
  only the fallback's wheel availability was checked there.
- The Pi's decisions equal the laptop's when the numbers inside torch/numpy are equal. The same
  pins and thread count (4) are used.

## Can only be checked on a real Pi

- The aarch64 offline branch itself (aarch64 binaries of uv and Python, the cp311 aarch64 wheels).
  Its logic ran on x86_64 stand-ins; the binaries could not be run here.
- **Pi 5 16 KB pages.** polars, the one jemalloc-based library in the pins, is removed. If anything
  else breaks on the 16 KB page size, setup.sh/start.sh print the fix (`kernel=kernel8.img` in
  `/boot/firmware/config.txt`, reboot); `doctor.sh` shows the page size. The detection is a heuristic
  (crash or page-size text on a system with pages above 4 KB).
- Whether decisions on aarch64 equal the laptop's bit for bit. Different CPUs can round floating
  point differently in torch; the Phase 2 comparison tool (`bridge/scripts/compare_decisions.py`)
  can check this on the Pi.
- Speed, heat and throttling (`vcgencmd` warnings), `nmcli`, browser launch, the systemd user
  service (`--autostart`), apt/`sudo` on Trixie.

## Choices made

- **uv + standalone Python 3.11** (python-build-standalone 3.11.17 `install_only_stripped`; the
  laptop runs 3.11.9, same minor version) in `.python/`; uv 0.12.13 (pinned) copied to `.tools/`.
- **Order:** offline, then internet via uv, then the system Python 3.10 to 3.13 with
  `requirements-pi-compat.txt` and a warning that decisions may differ. A later `setup.sh` run
  replaces a fallback environment with an exact one if it can.
- **Install with `--no-deps`**, since the pin list is complete (this also keeps ultralytics from
  pulling the GUI OpenCV). In the fallback, the GUI OpenCV is removed afterwards.
- **opencv-python-headless**: nothing in `bridge/` or `engine/` calls imshow/waitKey; no libGL.
- **polars and polars-runtime-32 dropped** from the pins: ultralytics imports them only in plotting
  code the live server never runs (proved by a run with the import blocked).
- **x86_64 PCs** get torch from PyTorch's CPU index (PyPI's x86_64 torch is the CUDA build, which
  does not import without ~3 GB of nvidia libraries); the Pi's PyPI wheel is already CPU-only.
- **Space check:** 2.0 GB for the environment plus the package itself (about 2.55 GB total), from the
  measured unpacked wheel size (1.33 GB) plus room for the largest download. If an older environment
  and the new one would not fit together, the old one is replaced in place (and it says so).
- **`start.sh` now stays open** (Ctrl+C stops everything) instead of returning to the prompt; it
  runs the server in its own process group so `stop.sh` and Ctrl+C reach every child.
- **Config** `smarttraffic.conf`: PORT, HOST (lan/local), VIDEO_DIR, BROWSER_VIDEO_DIR, SCENARIO.
  `bridge/` reads three environment variables from it: `SMART_TRAFFIC_VIDEO_DIR`,
  `SMART_TRAFFIC_BROWSER_VIDEO_DIR`, `SMART_TRAFFIC_TORCH_THREADS` (only set when the machine has
  fewer than 4 cores, with a note that decisions may then differ).
- **Self-test** waits up to 5 minutes for the server to answer (cold SD card), then watches it for 10 s.
- `bridge/out` is not copied from the pendrive to the SD card.
- The laptop's bridge venv was swapped to headless OpenCV for the decision test and restored.
