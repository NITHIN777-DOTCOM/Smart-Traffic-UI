#!/usr/bin/env bash
# Troubleshooting only: prints what is needed to diagnose a problem from one photo of the screen.
#   bash doctor.sh
[ -n "${BASH_VERSION:-}" ] || { echo "Please run this with bash:  bash $0"; exit 1; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT" || exit 1
# shellcheck source=tools/common.sh
. "$ROOT/tools/common.sh" 2>/dev/null || { echo "tools/common.sh is missing: copy the SmartTraffic folder from the pendrive again."; exit 1; }
ST_CONF="$ROOT/smarttraffic.conf"
PY="$ROOT/.venv/bin/python"

row() { printf '%-14s %s\n' "$1" "$2"; }
echo "===== Smart Traffic doctor, $(date '+%Y-%m-%d %H:%M') ====="
row "Folder" "$ROOT"
row "OS" "$(os_name)"
row "Arch" "$(uname -m), $(getconf LONG_BIT 2>/dev/null)-bit, memory page size $(page_size) (16384 is the Pi 5 default; the check below shows whether every library supports it)"
M="$(pi_model)"; [[ -n "$M" ]] && row "Pi model" "$M"
CFG="$(boot_config)"
if [[ -z "$CFG" ]]; then
  row "4 KB kernel" "no /boot/firmware/config.txt (not Raspberry Pi OS)"
elif kernel8_set; then
  row "4 KB kernel" "kernel=kernel8.img IS set in $CFG$( [[ "$(page_size)" != 4096 ]] && echo ' (but the page size is not 4096 yet: restart the Pi)')"
else
  row "4 KB kernel" "kernel=kernel8.img is not set in $CFG (normal; only needed if setup.sh says so)"
fi
row "Memory" "$(ram_mb) MB total, $(awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null) MB available"
row "Free space" "$(( $(free_kb "$ROOT" || echo 0) / 1024 )) MB in $ROOT"
if command -v vcgencmd >/dev/null 2>&1; then
  row "Temperature" "$(vcgencmd measure_temp 2>/dev/null | sed 's/temp=//') ; throttled $(vcgencmd get_throttled 2>/dev/null | sed 's/.*=//') (0x0 = fine)"
else
  row "Temperature" "$(awk '{printf "%.1f C", $1/1000}' /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo n/a)"
fi
row "System Python" "$(python3 --version 2>&1 | head -n 1)"
UV=""
for u in "$ROOT/.tools/uv" "$(command -v uv 2>/dev/null)"; do [[ -n "$u" && -x "$u" ]] && { UV="$u"; break; }; done
if [[ -n "$UV" ]]; then row "uv" "$("$UV" --version 2>&1)"; else row "uv" "not installed (setup.sh gets it)"; fi
if [[ -x "$PY" ]]; then
  row "Environment" "$("$PY" --version 2>&1) at .venv ; stamp: $(cat .venv/.smarttraffic-stamp 2>/dev/null || echo none) ; setup finished: $([[ -f .venv/.smarttraffic-ok ]] && echo yes || echo NO)"
  row "Libraries" "$("$PY" -c 'import torch, cv2, numpy; print("torch", torch.__version__, "(CUDA build: WRONG, needs +cpu)" if torch.version.cuda else "(CPU build)", "cv2", cv2.__version__, "numpy", numpy.__version__)' 2>&1 | tail -n 1)"
  # The same scan make_pendrive.ps1 runs: libraries that cannot load with 16 KB pages, missing libraries, CUDA builds.
  if [[ -f bridge/scripts/check_pagesize.py ]]; then
    echo "----- 16 KB page-size check of .venv (bridge/scripts/check_pagesize.py)"
    "$PY" -I bridge/scripts/check_pagesize.py --quiet --live bridge/config/live_modules.txt .venv 2>&1 | cut -c1-160
  fi
else
  row "Environment" "MISSING: run bash setup.sh"
fi
PORT="$(conf_get PORT 8000)"
if [[ -f run/server.pid ]] && kill -0 "$(cat run/server.pid)" 2>/dev/null; then
  row "Server" "running (process $(cat run/server.pid)), state: $(server_state "$PY" "$PORT")"
else
  row "Server" "not running"
fi
if port_busy "$PORT"; then row "Port $PORT" "in use by $(port_owner "$PORT")"; else row "Port $PORT" "free"; fi
row "Settings" "PORT=$PORT HOST=$(conf_get HOST lan) SCENARIO=$(conf_get SCENARIO default)"
for f in setup.log run/server.log run/selftest.log; do
  if [[ -s "$f" ]]; then echo; echo "----- last 30 lines of $f"; tail -n 30 "$f" | cut -c1-160; fi
done
