# Phase 2 plan: pendrive package for a Raspberry Pi

Branch `feat/live-backend`. Builds on Phase 1 (engine/, bridge/server/, API UI, pause, smooth
animation); nothing there is refactored. The PPO repo is not read; one final `git status` check.

Package layout (`pendrive/SmartTraffic/`, built by `bridge/scripts/make_pendrive.ps1`):

```
SmartTraffic/
  README_PI.md  setup.sh  start.sh  stop.sh  start.ps1  stop.ps1  requirements-pi.txt
  bridge/        code + config/ + data/ (no .venv, out, tests, caches)
  engine/        the model (48 files, checked against ENGINE_SOURCE.md at start)
  dist/          production UI build (no dev-only stress option)
  videos/        approach_east/south/west.mp4, what the browser plays
  media/model/   the normalised clips the model reads (bridge/out/videos on the laptop)
```

Steps, in order, one commit each:

1. **start/stop scripts** (`start.sh`, `stop.sh`, `start.ps1`, `stop.ps1`) at the package root:
   everything relative to the script's own folder; backend on 0.0.0.0:8000 in the background
   (PID + log in `run/`), wait until `/api/live` says running, print `http://localhost:8000` and
   the machine's LAN IP. Refuse if port 8000 is taken. Python: `.venv/` in the package (made by
   setup.sh); on Windows also `SMART_TRAFFIC_PYTHON` for testing without a package venv.
2. **requirements-pi.txt + setup.sh**: pins = exactly the distributions the live server imports
   (traced from a real run) plus their dependencies, at the laptop venv's versions, torch from
   PyPI (CPU aarch64 wheels) instead of the +cpu index; each checked for a cp311 aarch64 or pure
   wheel on PyPI. setup.sh: 64-bit + Python 3.11 checks, copy to ~/SmartTraffic, venv, pip install.
   `.gitattributes` keeps *.sh LF (already `*.sh text eol=lf`).
3. **make_pendrive.ps1**: npm run build, copy the parts above, rewrite the package's
   `bridge.yaml` `normalised_videos_dir` to `media/model`, fail if a clip is missing, print size.
   `pendrive/` in .gitignore.
4. **README_PI.md**: plain steps and troubleshooting.
5. **Test**: port 8000 free, build the package, run `start.ps1` from inside it >= 2 min with the
   UI open in headless Chrome (decisions, errors, per-frame vehicle movement), `stop.ps1`;
   `bash -n` and LF checks on the .sh files.
6. **Pi preset** (only after 1-5): `--preset pi` chosen by start.sh on ARM. A setting is kept only
   if its decisions on the same 2 minutes match the default exactly (compare_traces.py).
   Lighter browser copies of the clips if the model keeps reading the originals. Rebuild, re-test.

Choices made without asking are listed in PHASE2_REPORT.md.
