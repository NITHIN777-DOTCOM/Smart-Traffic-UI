# Shared helpers for setup.sh, start.sh, stop.sh and doctor.sh. Sourced, never run on its own
# (so it needs no exec bit and works from FAT32/exFAT/NTFS pendrives).

st_arch() {
  case "$(uname -m)" in
    aarch64|arm64) echo aarch64 ;;
    x86_64|amd64) echo x86_64 ;;
    *) uname -m ;;
  esac
}

# conf_get KEY DEFAULT [FILE]: value of KEY in smarttraffic.conf. Tolerates CRLF, quotes,
# spaces around "=" and trailing " # comments"; a blank value means "use the default".
conf_get() {
  local key=$1 default=$2 file=${3:-${ST_CONF:-smarttraffic.conf}} val
  val="$(grep -E "^[[:space:]]*${key}[[:space:]]*=" "$file" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '\r')"
  val="$(printf '%s' "$val" | sed -E 's/[[:space:]]+#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^"(.*)"$/\1/; s/^'"'"'(.*)'"'"'$/\1/')"
  if [[ -n "$val" ]]; then printf '%s' "$val"; else printf '%s' "$default"; fi
}

free_kb()  { df -Pk "$1" 2>/dev/null | awk 'NR==2 {print $4}'; }
ram_mb()   { awk '/^MemTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null; }
pi_model() { [[ -r /proc/device-tree/model ]] && tr -d '\000' < /proc/device-tree/model; true; }
page_size() { getconf PAGESIZE 2>/dev/null || echo unknown; }
os_name()  { (. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-$NAME}") || uname -s; }

# Is something listening on this TCP port? (0 = yes)
port_busy() {
  local p=$1
  if command -v ss >/dev/null 2>&1 && [[ -n "$(ss -H -ltn "sport = :$p" 2>/dev/null)" ]]; then return 0; fi
  (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null
}

# Who is using the port, for the message ("python3 (process 1234)" or a generic phrase).
port_owner() {
  local p=$1 who=""
  if command -v ss >/dev/null 2>&1; then
    who="$(ss -H -ltnp "sport = :$p" 2>/dev/null | grep -oE 'users:\(\("[^"]+",pid=[0-9]+' | head -n 1 | sed -E 's/users:\(\("([^"]+)",pid=([0-9]+)/\1 (process \2)/')"
  fi
  if [[ -z "$who" ]] && command -v lsof >/dev/null 2>&1; then
    who="$(lsof -nP -iTCP:"$p" -sTCP:LISTEN 2>/dev/null | awk 'NR==2 {print $1 " (process " $2 ")"}')"
  fi
  printf '%s' "${who:-another program}"
}

next_free_port() {  # first free port at or above $1
  local p=$1
  while port_busy "$p" && (( p < 65000 )); do p=$((p + 1)); done
  echo "$p"
}

lan_ip() {
  local ip=""
  ip="$(hostname -I 2>/dev/null | awk '{print $1}')" || true
  if [[ -z "$ip" ]] && command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1;i<=NF;i++) if ($i=="src") {print $(i+1); exit}}')" || true
  fi
  printf '%s' "$ip"
}

# Stop a process and everything it started. The server runs in its own process group
# (see st_launch), so one signal to the group reaches the model's helper processes too.
kill_tree() {
  local pid=$1 child
  for child in $(pgrep -P "$pid" 2>/dev/null); do kill_tree "$child"; done
  kill "$pid" 2>/dev/null || true
}
kill_group() {  # kill_group PID: TERM, wait up to 15 s, then KILL
  local pid=$1 i
  kill -0 "$pid" 2>/dev/null || return 0
  kill -TERM -- "-$pid" 2>/dev/null || kill_tree "$pid"
  for i in $(seq 1 15); do kill -0 "$pid" 2>/dev/null || return 0; sleep 1; done
  kill -KILL -- "-$pid" 2>/dev/null || true
  kill -KILL "$pid" 2>/dev/null || true
}

# st_launch LOGFILE CMD...: run CMD in the background in its own session; sets ST_PID.
st_launch() {
  local log=$1; shift
  if command -v setsid >/dev/null 2>&1; then
    setsid "$@" >"$log" 2>&1 < /dev/null &
  else
    "$@" >"$log" 2>&1 < /dev/null &
  fi
  ST_PID=$!
}

# Server state from /api/live ("starting", "running", "error", or "down" when it does not answer).
server_state() {  # server_state PYTHON PORT
  "$1" -c "import json,urllib.request
try: print(json.load(urllib.request.urlopen('http://127.0.0.1:$2/api/live', timeout=3))['state'])
except Exception: print('down')" 2>/dev/null || echo down
}

# ---- why did Python fail? -------------------------------------------------------------------
# classify_failure TEXT EXIT_CODE prints one word:
#   cuda            a GPU (CUDA) build of torch: it looks for NVIDIA libraries (libcudart, ...).
#                   torch then says "libcudart.so.*[0-9] not found in the system path", which has
#                   nothing to do with the memory page size.
#   pagesize        explicit page-size/alignment text from the loader, on a system with pages > 4 KB
#   missing_lib     a system library is missing or too old
#   python          an ordinary Python error (traceback, import error)
#   pagesize_maybe  a crash with no message (signal) on a system with pages > 4 KB
#   crash           a crash with no message on 4 KB pages
#   unknown
# Order matters: the page-size answers come only after every other explanation was ruled out.
classify_failure() {
  local txt=$1 rc=${2:-0} ps big=0
  ps="$(page_size)"; [[ "$ps" =~ ^[0-9]+$ ]] && (( ps > 4096 )) && big=1
  if grep -qE 'libcudart|libcupti|libcublas|libcudnn|libnccl|libnvrtc|libcusparse|libcufft|libcurand|libnvshmem|libcufile|libnvJitLink|not found in the system path|CUDA \(GPU\) build' <<<"$txt"; then
    echo cuda; return
  fi
  if (( big )) && grep -qiE 'ELF load command|page-aligned|not properly aligned|Unsupported system page size|<jemalloc>' <<<"$txt"; then
    echo pagesize; return
  fi
  if grep -qE 'cannot open shared object file|undefined symbol|GLIBC(XX)?_[0-9.]+.? not found' <<<"$txt"; then
    echo missing_lib; return
  fi
  if grep -qE 'Traceback \(most recent call last\)|ModuleNotFoundError|ImportError|SyntaxError|Error: ' <<<"$txt"; then
    echo python; return
  fi
  if (( rc >= 128 )) || grep -qE 'Segmentation fault|Bus error|Illegal instruction|core dumped|Aborted' <<<"$txt"; then
    if (( big )); then echo pagesize_maybe; else echo crash; fi
    return
  fi
  echo unknown
}

# Only a page-size answer counts; a CUDA or missing-library error never does.
looks_like_page_size() {
  case "$(classify_failure "$1" "${2:-0}")" in pagesize|pagesize_maybe) return 0 ;; *) return 1 ;; esac
}

CUDA_EXPLAIN='This is NOT a memory page-size problem. The PyTorch library in this environment is the GPU
  (NVIDIA CUDA) version: it looks for NVIDIA graphics libraries (libcudart, libcupti, ...) that a
  Raspberry Pi does not have, and then prints "libcudart.so... not found". Smart Traffic needs the CPU
  version of PyTorch ("+cpu"), which this package installs.
  Fix: copy the latest SmartTraffic folder from the pendrive and run   bash setup.sh   again
  (it removes the GPU version; with internet it downloads the CPU version from download.pytorch.org).'

PAGE_SIZE_EXPLAIN='Your Raspberry Pi runs a Linux kernel with 16 KB memory pages (the Pi 5 default). Most software
  works with it, but a library built for the usual 4 KB pages can crash or refuse to load.
  Raspberry Pi OS also ships a kernel with 4 KB pages (kernel8.img). Switching to it changes nothing
  else on the Pi, can be undone at any time, and is only slightly slower.'

page_size_manual() {
  local cfg; cfg="$(boot_config)"
  echo "  To switch by hand:  sudo nano ${cfg:-/boot/firmware/config.txt}"
  echo "     add this line at the very end:   kernel=kernel8.img"
  echo "     save (Ctrl+O, Enter, Ctrl+X), run   sudo reboot   then run   bash setup.sh   again."
  echo "  To undo it later: delete that line (or put back the backup copy of config.txt) and reboot."
}

# The Pi's boot configuration file (Bookworm and later: /boot/firmware/config.txt).
boot_config() {
  local c
  for c in /boot/firmware/config.txt /boot/config.txt; do [[ -f "$c" ]] && { echo "$c"; return; }; done
}
kernel8_set() {  # 0 when config.txt already has kernel=kernel8.img
  local cfg; cfg="$(boot_config)"
  [[ -n "$cfg" ]] && grep -qE '^[[:space:]]*kernel[[:space:]]*=[[:space:]]*kernel8\.img[[:space:]]*(#.*)?$' "$cfg"
}

# Last resort (setup.sh only): explain the 16 KB page size and ASK before touching the boot config.
offer_4k_kernel() {
  local cfg ans backup sudo=""
  [[ "$(id -u)" -ne 0 ]] && sudo="sudo"
  cfg="$(boot_config)"
  echo
  echo "  $PAGE_SIZE_EXPLAIN"
  if kernel8_set; then
    echo "  $cfg already has kernel=kernel8.img, but the page size is still $(page_size):"
    echo "  the Pi has not been restarted since. Run   sudo reboot   and then   bash setup.sh   again."
    return
  fi
  if [[ -z "$cfg" ]]; then
    echo "  No /boot/firmware/config.txt was found, so this is not a standard Raspberry Pi OS: nothing was changed."
    return
  fi
  if [[ ! -t 0 ]]; then
    page_size_manual
    return
  fi
  echo
  read -r -p "  Switch this Pi to the 4 KB kernel now? (y/N) " ans || ans=""
  if [[ ! "$ans" =~ ^[Yy]([Ee][Ss])?$ ]]; then
    echo "  Nothing was changed."
    page_size_manual
    return
  fi
  if [[ ! -f "$(dirname "$cfg")/kernel8.img" ]]; then
    echo "  $(dirname "$cfg")/kernel8.img does not exist, so the 4 KB kernel is not installed: nothing was changed."
    echo "  Update the system (sudo apt update && sudo apt full-upgrade) and run bash setup.sh again."
    return
  fi
  backup="$cfg.smarttraffic-backup-$(date +%Y%m%d-%H%M%S)"
  if ! $sudo cp -p "$cfg" "$backup"; then
    echo "  Could not back up $cfg: nothing was changed."; page_size_manual; return
  fi
  if ! kernel8_set; then
    # [all] so the line applies even if the file ends inside a [pi4]/[cm5] section.
    printf '\n[all]\n# Added by Smart Traffic setup.sh on %s: 4 KB memory pages. Undo: delete these two lines and reboot.\nkernel=kernel8.img\n' \
      "$(date '+%Y-%m-%d %H:%M')" | $sudo tee -a "$cfg" >/dev/null \
      || { echo "  Could not write $cfg: nothing was changed (backup: $backup)."; page_size_manual; return; }
  fi
  echo "  Done: kernel=kernel8.img was added to $cfg (backup of the old file: $backup)."
  echo "  Now restart the Pi:   sudo reboot"
  echo "  then run   bash setup.sh   again. To undo it later: delete that line (or put back the backup) and reboot."
}

# start.sh / doctor.sh: the explanation and the manual steps, without asking.
PAGE_SIZE_FIX="$PAGE_SIZE_EXPLAIN
  setup.sh can make the switch for you (it asks first); or do it by hand:
     sudo nano /boot/firmware/config.txt   add at the end:   kernel=kernel8.img
     save (Ctrl+O, Enter, Ctrl+X), run   sudo reboot   and run this again. Undo: delete the line, reboot."
