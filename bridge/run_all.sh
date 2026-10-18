#!/usr/bin/env bash
# Regenerate everything the UI shows from scratch: replay both modes, then convert.
#
#   cd bridge
#   ./run_all.sh                 # deployment manifest default
#   ./run_all.sh normal          # another manifest scenario
#
# Needs the venv (requirements.txt) and the normalised clips (scripts/prepare_media.py).
# The PPO repo must be at bridge.yaml's ppo_commit with a clean `git status`; both are checked.
# About 40 min on this laptop's CPU (the two replays run one after the other).
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ -x .venv/Scripts/python.exe ]]; then PY=.venv/Scripts/python.exe; else PY=.venv/bin/python; fi
export PYTHONDONTWRITEBYTECODE=1
stamp="$(date +%Y%m%d_%H%M%S)"
ppo_run="out/ppo_$stamp"
rr_run="out/round_robin_$stamp"

scenario_args=()
if [[ -n "${1:-}" ]]; then scenario_args=(--scenario "$1"); fi

"$PY" runner/run_replay.py --mode ppo --out "$ppo_run" --label run_all "${scenario_args[@]}"
"$PY" runner/run_replay.py --mode round_robin --out "$rr_run" --label run_all
"$PY" convert.py --ppo-run "$ppo_run" --rr-run "$rr_run"
echo "[run_all] done: $ppo_run + $rr_run -> ../public/data"
