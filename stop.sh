#!/usr/bin/env bash
# Stop Smart Traffic and everything it started (no leftover processes).
[ -n "${BASH_VERSION:-}" ] || { echo "Please run this with bash:  bash $0"; exit 1; }
set -u -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT" || exit 1
# shellcheck source=tools/common.sh
. "$ROOT/tools/common.sh" 2>/dev/null || { echo "tools/common.sh is missing." >&2; exit 1; }

FOUND=0
if [[ -f run/server.pid ]]; then
  PID="$(cat run/server.pid)"
  if [[ "$PID" =~ ^[0-9]+$ ]] && kill -0 "$PID" 2>/dev/null; then
    rm -f run/server.pid   # first, so a waiting start.sh knows this is a normal stop
    kill_group "$PID"; FOUND=1
  fi
  rm -f run/server.pid
fi
# Anything left over from a crash: servers started from this folder's environment.
for pid in $(pgrep -f "$ROOT/.venv/bin/python.* bridge/server/run.py" 2>/dev/null); do
  kill_group "$pid"; FOUND=1
done
if (( FOUND )); then echo "Smart Traffic stopped."; else echo "Smart Traffic is not running."; fi
