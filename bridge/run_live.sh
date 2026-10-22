#!/usr/bin/env bash
# Start the live backend: the 3 clips through engine/'s model in real time, plus the UI.
#
#   bridge/run_live.sh                      # PPO at start-up, port 8000
#   bridge/run_live.sh round_robin 8000     # start-up mode, port
#   NO_BUILD=1 bridge/run_live.sh           # skip the UI build check
#
# Then open http://127.0.0.1:8000/ (the backend serves the built UI, data, clips and API).
# Builds the UI first when dist/ is missing or older than src/ (needs npm), and checks engine/
# against engine/ENGINE_SOURCE.md. Needs the venv (requirements.txt) and the normalised clips
# (scripts/prepare_media.py). Ctrl+C stops it. The live trace goes to bridge/out/live_<timestamp>/.
set -euo pipefail

mode="${1:-ppo}"
port="${2:-8000}"
host="${HOST:-127.0.0.1}"
bridge="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(dirname "$bridge")"
if [[ -x "$bridge/.venv/Scripts/python.exe" ]]; then PY="$bridge/.venv/Scripts/python.exe"; else PY="$bridge/.venv/bin/python"; fi
[[ -x "$PY" ]] || { echo "No venv in $bridge/.venv (python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt)" >&2; exit 1; }
export PYTHONDONTWRITEBYTECODE=1

if [[ -z "${NO_BUILD:-}" ]]; then
  if [[ ! -f "$root/dist/index.html" ]] || [[ -n "$(find "$root/src" "$root/public/data" -type f -newer "$root/dist/index.html" -print -quit)" ]]; then
    echo "[run_live] building the UI (npm run build)"
    (cd "$root" && { [[ -d node_modules ]] || npm ci; } && npm run build)
  fi
fi

cd "$bridge"
"$PY" scripts/sync_engine.py --check
echo "[run_live] starting the backend: http://$host:$port/ (Ctrl+C to stop)"
exec "$PY" server/run.py --host "$host" --port "$port" --mode "$mode"
