#!/usr/bin/env bash
# Start Smart Traffic: the model runs live on the three clips and the UI is served on port 8000.
#
#   bash start.sh            # then open the address it prints
#   PORT=8080 bash start.sh  # another port
#
# Runs in the background (log: run/server.log). Stop it with: bash stop.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PORT="${PORT:-8000}"
mkdir -p run

PY=""
for candidate in "${SMART_TRAFFIC_PYTHON:-}" ".venv/bin/python" "bridge/.venv/bin/python"; do
  if [[ -n "$candidate" && -x "$candidate" ]]; then PY="$candidate"; break; fi
done
if [[ -z "$PY" ]]; then
  echo "No Python environment found. Run 'bash setup.sh' once first (it needs internet)." >&2
  exit 1
fi

if [[ -f run/server.pid ]] && kill -0 "$(cat run/server.pid)" 2>/dev/null; then
  echo "Smart Traffic is already running (PID $(cat run/server.pid)). Open http://localhost:$PORT"
  echo "To restart it: bash stop.sh && bash start.sh"
  exit 0
fi
if "$PY" -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(0 if s.connect_ex(('127.0.0.1', $PORT)) == 0 else 1)"; then
  echo "Port $PORT is already in use by another program. Close it, or start on another port: PORT=8080 bash start.sh" >&2
  exit 1
fi

# ARM boards get the "pi" preset, which is the same as the default: lighter settings changed the
# model's decisions, so the Pi runs the laptop's settings (see README_PI.md, PHASE2_REPORT.md).
PRESET_ARGS=()
case "$(uname -m)" in aarch64|arm64) PRESET_ARGS=(--preset pi) ;; esac

export PYTHONDONTWRITEBYTECODE=1
echo "Starting Smart Traffic (the model takes a minute or two to load)..."
nohup "$PY" bridge/server/run.py --host 0.0.0.0 --port "$PORT" "${PRESET_ARGS[@]}" > run/server.log 2>&1 &
echo $! > run/server.pid

# Healthy = the live loop reports "running" (model loaded, clips playing).
for _ in $(seq 1 600); do
  if ! kill -0 "$(cat run/server.pid)" 2>/dev/null; then
    echo "Smart Traffic stopped while starting. Last lines of run/server.log:" >&2
    tail -n 20 run/server.log >&2
    rm -f run/server.pid
    exit 1
  fi
  state="$("$PY" -c "import json,urllib.request
try: print(json.load(urllib.request.urlopen('http://127.0.0.1:$PORT/api/live', timeout=2))['state'])
except Exception: print('down')" 2>/dev/null || echo down)"
  if [[ "$state" == "running" ]]; then break; fi
  if [[ "$state" == "error" ]]; then
    echo "The model failed to start. Last lines of run/server.log:" >&2
    tail -n 20 run/server.log >&2
    exit 1
  fi
  sleep 1
done
if [[ "$state" != "running" ]]; then
  echo "Smart Traffic did not become ready within 10 minutes; see run/server.log" >&2
  exit 1
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
echo
echo "Smart Traffic is running."
echo "  On this device:            http://localhost:$PORT"
if [[ -n "$IP" ]]; then
  echo "  From another device (same Wi-Fi): http://$IP:$PORT"
fi
echo "Stop it with: bash stop.sh"
