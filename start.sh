#!/usr/bin/env bash
# Start Smart Traffic: the model runs live on the three clips and the page is served on port 8000.
#
#   bash start.sh                 start (stays open; Ctrl+C stops everything)
#   bash start.sh --autostart     also start it at every boot (--no-autostart undoes that)
#   bash start.sh --port 8080     use another port just this once
#
# Settings (port, who can connect, video folders, model) are in smarttraffic.conf.
[ -n "${BASH_VERSION:-}" ] || { echo "Please run this with bash:  bash $0"; exit 1; }
set -u -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT" || exit 1
# shellcheck source=tools/common.sh
. "$ROOT/tools/common.sh" 2>/dev/null || { echo "The package is incomplete (tools/common.sh is missing). Run bash setup.sh from the pendrive again." >&2; exit 1; }
ST_CONF="$ROOT/smarttraffic.conf"

PORT_ARG=""; AUTOSTART=""
while (( $# )); do
  case "$1" in
    --autostart) AUTOSTART=on ;;
    --no-autostart) AUTOSTART=off ;;
    --port) shift; PORT_ARG="${1:-}" ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see: bash start.sh --help)" >&2; exit 2 ;;
  esac
  shift
done

# ---- autostart on boot (systemd user service); not needed for normal use
UNIT="$HOME/.config/systemd/user/smarttraffic.service"
if [[ -n "$AUTOSTART" ]]; then
  command -v systemctl >/dev/null 2>&1 || { echo "Autostart needs systemd, which this system does not have." >&2; exit 1; }
  if [[ "$AUTOSTART" == "on" ]]; then
    mkdir -p "$(dirname "$UNIT")"
    cat > "$UNIT" <<UNITEOF
[Unit]
Description=Smart Traffic
After=network-online.target

[Service]
ExecStart=/usr/bin/env bash $ROOT/start.sh
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
UNITEOF
    systemctl --user daemon-reload && systemctl --user enable smarttraffic.service >/dev/null 2>&1
    loginctl enable-linger "$USER" >/dev/null 2>&1 || echo "(could not enable start-before-login; it will start when you log in)"
    echo "Smart Traffic will now start at every boot. Undo with: bash start.sh --no-autostart"
    echo "It starts now too, in the background; check with: systemctl --user status smarttraffic"
    systemctl --user start smarttraffic.service
  else
    systemctl --user disable --now smarttraffic.service >/dev/null 2>&1 || true
    rm -f "$UNIT"; systemctl --user daemon-reload 2>/dev/null || true
    echo "Autostart is off."
  fi
  exit 0
fi

# ---- Python: this folder's .venv only, never the system Python
PY="$ROOT/.venv/bin/python"
if [[ ! -x "$PY" ]] || ! "$PY" -c "import sys" >/dev/null 2>&1 || [[ ! -f "$ROOT/.venv/.smarttraffic-ok" ]]; then
  echo "Smart Traffic is not set up yet (or the setup did not finish). Run bash setup.sh first." >&2
  exit 1
fi

# ---- already running?
PIDFILE="$ROOT/run/server.pid"
mkdir -p "$ROOT/run"
if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Smart Traffic is already running (process $(cat "$PIDFILE")). Open http://localhost:$(conf_get PORT 8000)"
  echo "To restart it: bash stop.sh, then bash start.sh"
  exit 0
fi
rm -f "$PIDFILE"

# ---- settings
PORT="${PORT_ARG:-$(conf_get PORT 8000)}"
if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  echo "PORT must be a number between 1 and 65535 (found: $PORT). Fix it in smarttraffic.conf." >&2; exit 1
fi
case "$(conf_get HOST lan)" in
  local|localhost|127.0.0.1) BIND=127.0.0.1; LAN=0 ;;
  lan|all|0.0.0.0) BIND=0.0.0.0; LAN=1 ;;
  *) echo "HOST in smarttraffic.conf must be 'lan' or 'local'." >&2; exit 1 ;;
esac
VIDEO_DIR="$(conf_get VIDEO_DIR "")"
BROWSER_VIDEO_DIR="$(conf_get BROWSER_VIDEO_DIR "")"
SCENARIO="$(conf_get SCENARIO "")"
if [[ -n "$VIDEO_DIR" ]]; then
  [[ "$VIDEO_DIR" = /* ]] || VIDEO_DIR="$ROOT/$VIDEO_DIR"
  for c in north_blank east south west; do
    [[ -f "$VIDEO_DIR/$c.mp4" ]] || { echo "VIDEO_DIR ($VIDEO_DIR) has no $c.mp4. Fix VIDEO_DIR in smarttraffic.conf." >&2; exit 1; }
  done
  export SMART_TRAFFIC_VIDEO_DIR="$VIDEO_DIR"
fi
if [[ -n "$BROWSER_VIDEO_DIR" ]]; then
  [[ "$BROWSER_VIDEO_DIR" = /* ]] || BROWSER_VIDEO_DIR="$ROOT/$BROWSER_VIDEO_DIR"
  [[ -d "$BROWSER_VIDEO_DIR" ]] || { echo "BROWSER_VIDEO_DIR ($BROWSER_VIDEO_DIR) is not a folder. Fix it in smarttraffic.conf." >&2; exit 1; }
  export SMART_TRAFFIC_BROWSER_VIDEO_DIR="$BROWSER_VIDEO_DIR"
fi

# ---- port busy: say who, take the next free one
if port_busy "$PORT"; then
  NEXT="$(next_free_port "$PORT")"
  echo "Port $PORT is in use by $(port_owner "$PORT"). Using port $NEXT instead."
  PORT=$NEXT
fi

# ---- CPU threads: the tested setting is 4; fewer cores means fewer threads
CORES="$(nproc 2>/dev/null || echo 4)"
if [[ "$CORES" =~ ^[0-9]+$ ]] && (( CORES < 4 )); then
  export SMART_TRAFFIC_TORCH_THREADS="$CORES"
  echo "Note: this computer has $CORES CPU cores (the model was tested with 4 threads); decisions may differ very slightly."
fi
export PYTHONDONTWRITEBYTECODE=1

# ---- Raspberry Pi heat / power warning
if command -v vcgencmd >/dev/null 2>&1; then
  T="$(vcgencmd measure_temp 2>/dev/null | sed -E 's/[^0-9.]*([0-9.]+).*/\1/')"
  TH="$(vcgencmd get_throttled 2>/dev/null | sed 's/.*=//')"
  if [[ -n "$T" ]] && awk "BEGIN {exit !($T >= 75)}"; then
    echo "WARNING: the Pi is hot (${T} C). Give it airflow or a fan, or it will slow itself down."
  fi
  if [[ "$TH" =~ ^0x[0-9a-fA-F]+$ ]] && (( (TH & 0xF) != 0 )); then
    echo "WARNING: the Pi reports under-voltage or throttling right now ($TH). Use the official power supply and cool it."
  elif [[ "$TH" =~ ^0x[0-9a-fA-F]+$ ]] && (( (TH & 0xF0000) != 0 )); then
    echo "Note: the Pi was throttled or under-powered earlier since it booted ($TH)."
  fi
fi

# ---- start the server in its own process group
ARGS=(bridge/server/run.py --host "$BIND" --port "$PORT")
[[ "$(st_arch)" == "aarch64" ]] && ARGS+=(--preset pi)
[[ -n "$SCENARIO" ]] && ARGS+=(--scenario "$SCENARIO")
echo "Starting Smart Traffic (the model takes a minute or two to load)..."
st_launch "$ROOT/run/server.log" "$PY" "${ARGS[@]}"
SPID=$ST_PID
echo "$SPID" > "$PIDFILE"

STOPPING=0
cleanup() {
  (( STOPPING )) && return
  STOPPING=1
  echo
  echo "Stopping Smart Traffic..."
  kill_group "$SPID"
  rm -f "$PIDFILE"
  echo "Stopped."
}
trap 'cleanup; exit 0' INT TERM HUP
trap cleanup EXIT

show_failure() {
  echo "$1" >&2
  tail -n 20 "$ROOT/run/server.log" >&2
  local txt; txt="$(tail -n 60 "$ROOT/run/server.log" 2>/dev/null)"
  case "$(classify_failure "$txt" "${2:-0}")" in   # a CUDA or missing-library error is never called a page-size problem
    cuda) echo >&2; echo "$CUDA_EXPLAIN" >&2 ;;
    pagesize|pagesize_maybe) echo >&2; echo "$PAGE_SIZE_FIX" >&2 ;;
  esac
  echo "More help: bash doctor.sh" >&2
}

STATE=down
for ((i = 1; i <= 900; i++)); do
  if ! kill -0 "$SPID" 2>/dev/null; then
    wait "$SPID" 2>/dev/null; RC=$?
    rm -f "$PIDFILE"; STOPPING=1
    show_failure "Smart Traffic stopped while starting. Last lines of run/server.log:" "$RC"
    exit 1
  fi
  STATE="$(server_state "$PY" "$PORT")"
  [[ "$STATE" == "running" ]] && break
  if [[ "$STATE" == "error" ]]; then
    show_failure "The model failed to start. Last lines of run/server.log:"
    exit 1
  fi
  (( i % 20 == 0 )) && echo "  still loading... (${i} s)"
  sleep 1
done
if [[ "$STATE" != "running" ]]; then
  show_failure "Smart Traffic did not become ready within 15 minutes. Last lines of run/server.log:"
  exit 1
fi

IP="$(lan_ip)"
echo
echo "Smart Traffic is running."
echo "  On this device:                   http://localhost:$PORT"
if (( LAN )) && [[ -n "$IP" ]]; then
  echo "  From another device (same Wi-Fi): http://$IP:$PORT"
fi
echo "Press Ctrl+C here to stop it (or run bash stop.sh from another window)."

# ---- open a browser when there is a screen and a browser
if [[ -z "${INVOCATION_ID:-}" && ( -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ) && "$(id -u)" -ne 0 ]]; then
  for b in chromium chromium-browser firefox; do
    if command -v "$b" >/dev/null 2>&1; then
      ( nohup "$b" "http://localhost:$PORT" >/dev/null 2>&1 & ) 2>/dev/null
      break
    fi
  done
fi

# ---- stay until the server ends or Ctrl+C
while kill -0 "$SPID" 2>/dev/null; do sleep 1; done
if [[ ! -f "$PIDFILE" ]]; then   # bash stop.sh removed it first: a normal stop
  STOPPING=1; echo "Smart Traffic was stopped."; exit 0
fi
if (( ! STOPPING )); then
  rm -f "$PIDFILE"; STOPPING=1
  show_failure "Smart Traffic stopped unexpectedly. Last lines of run/server.log:"
  exit 1
fi
