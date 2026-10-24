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

PAGE_SIZE_FIX='The Raspberry Pi 5 uses a 16 KB memory page size by default and a library does not support it.
  Fix: run   sudo nano /boot/firmware/config.txt   and add this line at the end:   kernel=kernel8.img
  Save (Ctrl+O, Enter, Ctrl+X), run   sudo reboot   and then run this again.'

# Do the error lines look like the 16 KB page-size problem? ($1 = text, $2 = exit code)
looks_like_page_size() {
  local ps; ps="$(page_size)"
  [[ "$ps" =~ ^[0-9]+$ ]] && (( ps > 4096 )) || return 1
  grep -qiE 'page size|jemalloc|static TLS|Segmentation fault|Illegal instruction|Bus error' <<<"$1" && return 0
  [[ "${2:-0}" -ge 128 ]]
}
