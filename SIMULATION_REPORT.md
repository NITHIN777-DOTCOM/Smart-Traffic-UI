# Emulated Raspberry Pi test of the `fix/pi5-pagesize` package

**Result:** on emulated 64-bit ARM, with no network, the package does what the Pi user does:
`bash setup.sh` then `bash start.sh`. setup.sh finishes with "Setup complete", torch is the CPU
build, the backend becomes healthy and makes decisions with no errors, and stop.sh leaves nothing
running. The test found one real bug, which is fixed: `run_replay.py` crashed in the installed
package. Decision equality on ARM is shown for the first decision only (partial; see below).

Date: 2026-12-05. Branch `fix/pi5-pagesize`. The package was built by `make_pendrive.ps1`, then rebuilt
after the fix.

## Setup

| Item | Value |
|---|---|
| Host | Windows 11 laptop, Docker Desktop 29.5.3 (linux/amd64) |
| Emulation | `docker run --platform linux/arm64` (QEMU user-mode emulation) |
| Image | `debian:trixie` (arm64) plus the tools Raspberry Pi OS Lite has by default: `sudo procps iproute2 curl ca-certificates python3`. The user `tester` is a normal user with passwordless sudo, like the Pi's first user. These were installed while building the image, which had network; every test ran with `--network none`. |
| Inside the container | `uname -m` = **aarch64**, Debian GNU/Linux 13 (trixie), page size 4096, 8 CPUs, 7.8 GB memory, network: loopback only |
| Package | `pendrive/SmartTraffic` mounted **read-only** at `/media/tester/Projects/pendrive/SmartTraffic`, like a pendrive (writing to it fails with "Read-only file system") |

## Checks

| # | Check | Result | Time |
|---|---|---|---|
| 1 | `uname -m` in the container | PASS: `aarch64` | |
| 2 | `cd /media/tester/Projects/pendrive/SmartTraffic && bash setup.sh` (offline route) | **PASS**: "offline install files found on the pendrive: no internet needed", then copy, Python 3.11 unpacked, libraries installed, `torch 2.14.1+cpu \| numpy 2.4.6 \| cv2 5.0.0`, "environment ready (exact)", self-test "started and ran without errors", **"Setup complete. Run: bash start.sh"**, exit 0. No apt, sudo or internet was needed. | 7 min 4 s |
| 3 | `import torch` in `~/SmartTraffic/.venv` | **PASS**: `2.14.1+cpu`, `torch.version.cuda = None`, machine `aarch64`, 8 threads | |
| 4 | `cd ~/SmartTraffic && bash start.sh` | **PASS**: "Smart Traffic is running. On this device: http://localhost:8000" after about 60 s of "still loading". `/api/live`: `starting`, then `running`, `error: None`. The UI answers HTTP 200. | |
| 5 | At least 2 decisions | **PASS**: decision 1 at +5.4 min, decision 2 at +12.4 min (`decisions=2`, `error=None`). `run/server.log`: 0 tracebacks or errors; it shows `engine/ verified: 48 files`, `preset pi`. | 12.4 min |
| 6 | `bash stop.sh`, then no processes left | **PASS**: "Smart Traffic stopped." start.sh then exited with "Smart Traffic was stopped.", exit 0. No Smart Traffic process was left, and port 8000 was free. | 12.5 s |
| 7 | Second `bash setup.sh` | **PASS**: "the existing environment is complete and up to date: kept", self-test OK, "Setup complete" | 2 min 52 s |
| 8 | `bash doctor.sh` (extra) | **PASS**: Arch aarch64; torch `2.14.1+cpu (CPU build)`; the 16 KB scan of the installed `.venv` reported 0 misaligned, 0 unresolved, CPU build (OK, exit 0); "4 KB kernel: no /boot/firmware/config.txt (not Raspberry Pi OS)", which is correct for this container | |
| 9 | `run_replay.py` + `compare_decisions.py` against the laptop run `ppo_20261018_204045` | **First run FAIL**: a bug, fixed below. **After the fix: PARTIAL PASS.** The first decision (t = 0 s) is the same on ARM and on the laptop: `NS-protected -> NS-protected, switch=True, rule=None` (`[decisions] SAME`). The replay was stopped on request after 56 min at clip time 7.8 s of 31 s, so the t = 30 s decision was never reached. | 56 min for 7.8 s of clip |

Emulation is very slow: QEMU runs the model about 40 to 50 times slower than the laptop. That is why
the live run needed 12 minutes for 2 decisions, and why the live server skipped frames to keep up
(`droppedFrames` 5693). A real Pi runs its ARM code natively.

## Bug found and fixed

**`run_replay.py` crashed in the installed package:** `FileNotFoundError: [Errno 2] No such file
or directory: 'git'`, in `bridge_common.bridge_git()`. That function asks git for the commit of the
UI repo, to record it in the run's manifest. The pendrive package has no `.git` folder, and the Pi
usually has no git, so it crashed after 27 s, before the first frame. FIX_PI5_REPORT.md tells the Pi
user to run exactly this command to check decisions on the Pi.

- Fix (`bridge/bridge_common.py`, commit `b195fe1`): if git is missing or the folder is not a git
  checkout, the manifest records `commit: None, bridge_dirty: None` and a note, instead of crashing.
  In the git checkout on the laptop it still records the commit, as before. Readers of the
  manifest (`convert.py`) already use `.get()`, so `None` is safe. `engine/` was not touched.
- The live server (`start.sh`) never calls this function, so it was not affected.
- Tested: the patched file in the ARM container gives `{'commit': None, ...}` and the replay runs
  (row 9); on the laptop it gives the commit hash.
- The package was rebuilt with the fix (`make_pendrive.ps1 -SkipBuild`: 956.8 MB, 242 files,
  "Pi 5 check OK"). `pendrive/SmartTraffic/bridge/bridge_common.py` contains the fix.

## Page-size scan of the rebuilt package

`check_pagesize.py pendrive/SmartTraffic/offline/{wheels, python-3.11-aarch64.tar.gz, uv-aarch64}`:

    433 ELF files from 20 sources; 162 on the live path
    RESULT: 0 live-path libraries not 16 KB aligned, 0 unresolved on the live path,
            torch CPU build or absent -> OK (exit 0)

## Observations (not bugs)

- `Can't open MIDR_EL1 sysfs entry` at torch start-up: oneDNN's CPU-detection warning. QEMU does
  not provide that CPU register file; a real Pi does. Harmless.
- `ss` says "Cannot open netlink socket" under QEMU user emulation. The scripts' port check falls
  back to `/dev/tcp` and worked: the port was reported free after stop.
- `[tee] <defunct>` zombie processes inside the container come from setup.sh's log redirection
  (`exec > >(tee ...)`). They were re-parented to the container's PID 1 (`sleep infinity`), which
  never cleans up its children. On a Pi, systemd cleans them up. It is a test artifact.
- The setup self-test runs with the default preset and the live server with `--preset pi`. Both
  log "bridge.yaml as is", so the settings are identical.

## What was not tested here, and still needs a real Pi 5

- **16 KB pages at runtime.** The emulator uses 4 KB pages. The static scan shows every library on
  the live path is 16 KB (in fact 64 KB) aligned, but only a Pi 5 on its default kernel can confirm
  that everything loads and runs. If it does not, setup.sh asks about the 4 KB kernel, as a last resort.
- **Decision equality beyond the first decision on ARM.** On the Pi:
  `cd ~/SmartTraffic/bridge && ../.venv/bin/python runner/run_replay.py --mode ppo --max-seconds 120 --preset pi --out out/pi_check`,
  then compare with the laptop's `ppo_20261018_204045` using `scripts/compare_decisions.py`. The
  reference run is not in the package, so copy it from the laptop's `bridge/out`. With the fix
  above, this no longer crashes.
- **Real speed, temperature and throttling, and video playback in the Pi's browser.** Emulation
  timings say nothing about Pi speed.
- **Raspberry Pi OS itself:** the real `/boot/firmware/config.txt` (the kernel question, backup and
  undo), Desktop auto-opening the browser, `vcgencmd` temperature readings, and `--autostart`.
- **The online install route.** Every test ran with `--network none`, which is the route a Pi
  without internet uses.

## Clean-up

The test container `st-pisim`, the image `st-pisim:trixie` and the pulled `debian:trixie` (arm64)
were removed. The container `healthcare_postgres` and the image `postgres:16-alpine` existed before
and were kept. Docker's build cache from the image build was not pruned, so other projects' cache is
left alone.
