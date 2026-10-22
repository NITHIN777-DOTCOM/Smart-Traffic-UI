#!/usr/bin/env bash
# Stop Smart Traffic (started with start.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
if [[ ! -f run/server.pid ]]; then
  echo "Smart Traffic is not running."
  exit 0
fi
PID="$(cat run/server.pid)"
if kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  for _ in $(seq 1 15); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$PID" 2>/dev/null; then kill -9 "$PID"; fi
  echo "Smart Traffic stopped."
else
  echo "Smart Traffic was not running."
fi
rm -f run/server.pid
