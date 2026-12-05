#!/usr/bin/env bash
# Smart Traffic: one-time setup. Run it from the pendrive:   bash setup.sh
#
# Copies this folder to ~/SmartTraffic and builds a private Python 3.11 environment there with
# the exact library versions the model was tested with, so the decisions match the laptop's.
# Order of attempts (the first that works wins):
#   1. offline/   Python, uv and every library from the pendrive; needs no internet (64-bit ARM)
#   2. internet   uv fetches Python 3.11 and the same libraries; no sudo, no apt
#   3. fallback   the system Python (3.10-3.13) with version ranges; decisions may differ slightly
# Safe to run again: a working environment is kept, a new one is built next to it and swapped in
# only when it works. Everything is logged to ~/SmartTraffic/setup.log.
[ -n "${BASH_VERSION:-}" ] || { echo "Please run this with bash:  bash $0"; exit 1; }
set -u -o pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
DEST="${SMART_TRAFFIC_HOME:-$HOME/SmartTraffic}"
mkdir -p "$DEST" 2>/dev/null || { echo "SETUP STOPPED: cannot create $DEST. Check that your home folder is writable." >&2; exit 1; }
DEST="$(cd "$DEST" && pwd -P)"
LOG="$DEST/setup.log"
exec > >(tee -a "$LOG") 2>&1

# shellcheck source=tools/common.sh
. "$SRC/tools/common.sh" 2>/dev/null || { echo "SETUP STOPPED: tools/common.sh is missing from $SRC. Copy the whole SmartTraffic folder from the pendrive again." >&2; exit 1; }

UV_VERSION="0.12.13"
# torch and torchvision are the CPU builds (+cpu) from PyTorch's own index, on the Pi AND on a PC:
# PyPI's Linux torch is a CUDA build on both aarch64 and x86_64 (it needs ~3 GB of NVIDIA libraries,
# and without them `import torch` fails with "libcudart.so.*[0-9] not found"). The laptop uses +cpu too.
EXTRA_INDEX=(--extra-index-url https://download.pytorch.org/whl/cpu)
# uv would otherwise take each library only from that index (it holds old copies of some, e.g. requests).
UV_INDEX=("${EXTRA_INDEX[@]}" --index-strategy unsafe-best-match)
# Space the environment needs on top of the package itself (~0.6 GB): the libraries unpack to
# ~1.35 GB, Python ~0.1 GB, plus ~0.5 GB of room for the biggest download (torch, 0.45 GB).
ENV_NEED_KB=2000000
IMPORT_MODULES="numpy scipy sklearn torch torchvision cv2 ultralytics lap matplotlib PIL yaml requests psutil fastapi starlette pydantic uvicorn websockets sumolib"
IMPORT_CHECK="import sys, ${IMPORT_MODULES// /, }
if torch.version.cuda: sys.exit('torch ' + torch.__version__ + ' is a CUDA (GPU) build; this needs the CPU build (+cpu)')
print('torch', torch.__version__, '| numpy', numpy.__version__, '| cv2', cv2.__version__)"
# After a failed check: import one module at a time, so the screen can say which one failed and
# why (its last error line), or which one was being imported when Python crashed with no message.
IMPORT_PROBE="import importlib, sys, traceback
for m in '$IMPORT_MODULES'.split():
    print('TRY', m, flush=True)
    try:
        importlib.import_module(m)
    except BaseException as e:
        line = traceback.format_exception_only(type(e), e)[-1].strip().replace(chr(10), ' ')
        print('FAIL', m, line[:400], flush=True)
        sys.exit(3)
    print('OK', m, flush=True)
import torch
if torch.version.cuda:
    print('FAIL torch', 'torch ' + torch.__version__ + ' is a CUDA (GPU) build; this needs the CPU build (+cpu)', flush=True)
    sys.exit(4)"

say()  { echo "$*"; }
step() { echo; echo "== $*"; }
warn() { echo "   WARNING: $*"; }
fail() {  # fail "what happened" "what to do"
  echo
  echo "SETUP STOPPED: $1"
  [[ -n "${2:-}" ]] && printf '  What to do: %s\n' "$2"
  echo "  (Details are in $LOG)"
  exit 1
}

echo "=== Smart Traffic setup, $(date '+%Y-%m-%d %H:%M:%S') ==="

# ---------------------------------------------------------------- helpers
fetch() {  # fetch URL DEST: curl, else wget, else python3; 4 tries
  local url=$1 dest=$2 i
  for i in 1 2 3 4; do
    if command -v curl >/dev/null 2>&1; then
      curl -fL --connect-timeout 15 --retry 2 -# -o "$dest" "$url" && return 0
    elif command -v wget >/dev/null 2>&1; then
      wget -q --show-progress -T 20 -t 2 -O "$dest" "$url" && return 0
    elif command -v python3 >/dev/null 2>&1; then
      python3 -c "import sys,urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])" "$url" "$dest" && return 0
    else
      return 1
    fi
    echo "   download failed (try $i of 4), retrying..."
    sleep $((i * 3))
  done
  return 1
}

net_ok() {
  if command -v curl >/dev/null 2>&1; then curl -fsS -m 10 -o /dev/null https://pypi.org/simple/pip/ 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then wget -q -T 10 -t 1 --spider https://pypi.org/simple/pip/ 2>/dev/null
  elif command -v python3 >/dev/null 2>&1; then python3 -c "import urllib.request; urllib.request.urlopen('https://pypi.org/simple/pip/', timeout=10)" 2>/dev/null
  else return 1; fi
}

WATCH_DIR=""
run_logged() {  # run_logged "what it does" CMD...: output to the log, a progress line every 15 s
  local label=$1; shift
  say "   $label ..."
  "$@" >>"$LOG" 2>&1 &
  local pid=$! t0=$SECONDS el mb=""
  while kill -0 "$pid" 2>/dev/null; do
    sleep 1
    el=$((SECONDS - t0))
    if (( el > 0 && el % 15 == 0 )); then
      [[ -n "$WATCH_DIR" && -d "$WATCH_DIR" ]] && mb=", $(du -sm "$WATCH_DIR" 2>/dev/null | cut -f1) MB so far"
      say "   ... still working ($((el / 60)) min $((el % 60)) s$mb)"
    fi
  done
  wait "$pid"
}

with_retries() {  # with_retries N "label" CMD...
  local n=$1 label=$2 i; shift 2
  for ((i = 1; i <= n; i++)); do
    run_logged "$label${i:+ (try $i of $n)}" "$@" && return 0
    say "   that did not work; waiting a moment before trying again"
    sleep $((i * 5))
  done
  return 1
}

tail_log() { tail -n "${1:-12}" "$LOG" | sed 's/^/      | /'; }

# ---------------------------------------------------------------- 1. the computer
step "Checking this computer"
ARCH="$(st_arch)"
BITS="$(getconf LONG_BIT 2>/dev/null || echo unknown)"
say "   $(os_name), $(uname -m), ${BITS}-bit userland, memory page size $(page_size)"
[[ "$(uname -s)" == "Linux" ]] || fail "this is not Linux ($(uname -s))." "On Windows use start.ps1 (see README_PI.md)."
if [[ "$BITS" != "64" || ( "$ARCH" != "aarch64" && "$ARCH" != "x86_64" ) ]]; then
  fail "this needs a 64-bit system (found: $(uname -m), ${BITS}-bit)." \
       "Re-flash the SD card with 'Raspberry Pi OS (64-bit)' using Raspberry Pi Imager, then run bash setup.sh again."
fi
MODEL="$(pi_model)"
[[ -n "$MODEL" ]] && say "   $MODEL"
if [[ "$MODEL" =~ Raspberry\ Pi\ (Zero|[1-3])([^0-9]|$) ]]; then
  warn "this is an older Raspberry Pi. The AI model will be very slow (a Raspberry Pi 4 or 5 is recommended). Continuing."
fi
RAM="$(ram_mb)"
if [[ -n "$RAM" ]]; then
  say "   ${RAM} MB memory"
  (( RAM < 1900 )) && warn "less than 2 GB of memory. The model may run out of memory and stop. Close other programs; a 4 GB or 8 GB Pi is better."
fi

# Offline files on the pendrive (64-bit ARM only)?
OFFLINE=0
if [[ "$ARCH" == "aarch64" && -f "$SRC/offline/uv-aarch64" && -f "$SRC/offline/python-3.11-aarch64.tar.gz" ]] \
   && compgen -G "$SRC/offline/wheels/torch-*.whl" >/dev/null; then
  OFFLINE=1
  say "   offline install files found on the pendrive: no internet needed"
elif [[ "$ARCH" == "aarch64" ]]; then
  say "   no offline install files in this folder: the internet will be used"
fi

# ---------------------------------------------------------------- 2. space
step "Checking free space"
PKG_KB="$(du -sk --exclude="$SRC/offline" --exclude="$SRC/.venv" --exclude="$SRC/.venv.new" --exclude="$SRC/run" --exclude="$SRC/bridge/out" "$SRC" 2>/dev/null | cut -f1)"
[[ -z "$PKG_KB" || "$PKG_KB" -lt 1 ]] && PKG_KB=700000
HAVE_PKG=0; [[ "$SRC" == "$DEST" || -f "$DEST/engine/ENGINE_SOURCE.md" ]] && HAVE_PKG=1
NEED_KB=$ENV_NEED_KB
(( HAVE_PKG )) || NEED_KB=$((NEED_KB + PKG_KB))
FREE_KB="$(free_kb "$DEST")"
OLD_VENV_KB=0; [[ -d "$DEST/.venv" ]] && OLD_VENV_KB="$(du -sk "$DEST/.venv" 2>/dev/null | cut -f1)"
say "   needed about $((NEED_KB / 1024)) MB, free $((${FREE_KB:-0} / 1024)) MB in $DEST"
FREE_BEFORE_CLEAN=0
if [[ -n "$FREE_KB" ]] && (( FREE_KB < NEED_KB )); then
  if (( FREE_KB + OLD_VENV_KB >= NEED_KB )) && [[ "$OLD_VENV_KB" -gt 0 ]]; then
    say "   not enough room for a second copy of the environment: the old one will be replaced in place"
    FREE_BEFORE_CLEAN=1
  else
    fail "not enough free space: about $((NEED_KB / 1024)) MB are needed, $((FREE_KB / 1024)) MB are free." \
"free some space, then run bash setup.sh again. Quick ways:
      sudo apt clean
      sudo apt autoremove
      empty the Trash (right-click the Trash on the desktop), delete large files in Downloads
      or use a bigger SD card"
  fi
fi

# ---------------------------------------------------------------- 3. copy the package
step "Copying the package to $DEST"
if [[ "$SRC" == "$DEST" ]]; then
  say "   already running from $DEST"
else
  KEEP_CONF=""
  if [[ -f "$DEST/smarttraffic.conf" ]]; then KEEP_CONF="$(mktemp)"; cp "$DEST/smarttraffic.conf" "$KEEP_CONF"; fi
  # Not copied: the offline files (they stay on the pendrive), old environments, run state, old traces.
  if ! tar -C "$SRC" --exclude=./offline --exclude=./.venv --exclude=./.venv.new --exclude=./.python \
         --exclude=./run --exclude=./bridge/out --exclude=./setup.log -cf - . | tar -C "$DEST" -xf -; then
    fail "copying the files failed (is the pendrive still plugged in, and is there space left?)." \
         "check the pendrive and run bash setup.sh again."
  fi
  if [[ -n "$KEEP_CONF" ]]; then cp "$KEEP_CONF" "$DEST/smarttraffic.conf"; rm -f "$KEEP_CONF"; fi
  say "   done"
fi
chmod +x "$DEST"/*.sh 2>/dev/null || true
cd "$DEST" || fail "cannot enter $DEST."
mkdir -p run

# ---------------------------------------------------------------- 4. the Python environment
VENV="$DEST/.venv"
VENV_NEW="$DEST/.venv.new"
REQ_HASH="$(sha256sum requirements-pi.txt 2>/dev/null | cut -c1-16)"
WANT_STAMP="exact $REQ_HASH"
UVBIN=""
MODE=""

env_works() {  # env_works PYTHON: runs and imports everything
  [[ -x "$1" ]] && "$1" -c "$IMPORT_CHECK" >/dev/null 2>&1
}

uv_ok() { [[ -x "$1" ]] && "$1" --version >/dev/null 2>&1; }

find_uv() {
  if (( OFFLINE )); then
    mkdir -p "$DEST/.tools"
    cp "$SRC/offline/uv-aarch64" "$DEST/.tools/uv" && chmod +x "$DEST/.tools/uv"
    uv_ok "$DEST/.tools/uv" && { UVBIN="$DEST/.tools/uv"; return 0; }
  fi
  uv_ok "$DEST/.tools/uv" && { UVBIN="$DEST/.tools/uv"; return 0; }
  command -v uv >/dev/null 2>&1 && uv_ok "$(command -v uv)" && { UVBIN="$(command -v uv)"; return 0; }
  return 1
}

get_uv_online() {
  local name="uv-$ARCH-unknown-linux-gnu.tar.gz" base="https://github.com/astral-sh/uv/releases/download/$UV_VERSION" tmp sha
  tmp="$(mktemp -d)"
  say "   downloading uv $UV_VERSION"
  if fetch "$base/$name" "$tmp/$name" && fetch "$base/$name.sha256" "$tmp/sum"; then
    sha="$(cut -d' ' -f1 "$tmp/sum")"
    if [[ "$(sha256sum "$tmp/$name" | cut -d' ' -f1)" == "$sha" ]] && tar -xzf "$tmp/$name" -C "$tmp"; then
      mkdir -p "$DEST/.tools"
      cp "$tmp"/uv-*/uv "$DEST/.tools/uv" && chmod +x "$DEST/.tools/uv"
    fi
  fi
  rm -rf "$tmp"
  uv_ok "$DEST/.tools/uv" && { UVBIN="$DEST/.tools/uv"; return 0; }
  return 1
}

# Each build_* makes $VENV_NEW or returns non-zero.
build_offline() {
  say "   Python 3.11, uv and all libraries from the pendrive (no internet)"
  local pybin="$DEST/.python/python/bin/python3.11" req="$DEST/requirements-pi.txt" wheels="$SRC/offline/wheels"
  if ! "$pybin" --version >/dev/null 2>&1; then
    rm -rf "$DEST/.python.new"; mkdir -p "$DEST/.python.new"
    run_logged "Unpacking Python 3.11" tar -xzf "$SRC/offline/python-3.11-aarch64.tar.gz" -C "$DEST/.python.new" || return 1
    rm -rf "$DEST/.python"; mv "$DEST/.python.new" "$DEST/.python"
    "$pybin" --version >/dev/null 2>&1 || { say "   the bundled Python does not run on this system"; return 1; }
  fi
  rm -rf "$VENV_NEW"; WATCH_DIR="$VENV_NEW"
  if find_uv; then
    export UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
    if run_logged "Creating the environment" "$UVBIN" venv --python "$pybin" "$VENV_NEW" \
       && run_logged "Installing libraries (a few minutes)" "$UVBIN" pip install --python "$VENV_NEW/bin/python" \
            --no-cache --no-build --no-deps --no-index --find-links "$wheels" -r "$req"; then
      WATCH_DIR=""; return 0
    fi
    say "   uv could not finish; trying plain pip from the same files"
    rm -rf "$VENV_NEW"
  fi
  run_logged "Creating the environment" "$pybin" -m venv "$VENV_NEW" || return 1
  run_logged "Installing libraries (a few minutes)" "$VENV_NEW/bin/python" -m pip install --no-cache-dir \
      --disable-pip-version-check --only-binary=:all: --no-deps --no-index --find-links "$wheels" -r "$req" || return 1
  WATCH_DIR=""
}

build_online() {
  say "   Python 3.11 and all libraries from the internet (no sudo, no apt)"
  net_ok || { say "   no internet connection"; return 1; }
  find_uv || get_uv_online || { say "   could not get uv"; return 1; }
  export UV_PYTHON_INSTALL_DIR="$DEST/.python-uv" UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 UV_PYTHON_PREFERENCE=only-managed
  with_retries 3 "Downloading Python 3.11" "$UVBIN" python install 3.11 || return 1
  rm -rf "$VENV_NEW"; WATCH_DIR="$VENV_NEW"
  run_logged "Creating the environment" "$UVBIN" venv --python 3.11 "$VENV_NEW" || return 1
  with_retries 3 "Downloading and installing libraries (several minutes, about 1 GB)" "$UVBIN" pip install \
      --python "$VENV_NEW/bin/python" --no-cache --no-build --no-deps "${UV_INDEX[@]}" -r "$DEST/requirements-pi.txt" || return 1
  WATCH_DIR=""
}

build_compat() {
  say "   FALLBACK: the system Python with library version ranges"
  net_ok || { say "   no internet connection"; return 1; }
  local syspy="" c v
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    command -v "$c" >/dev/null 2>&1 || continue
    v="$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" || continue
    case "$v" in 3.10|3.11|3.12|3.13) syspy="$(command -v "$c")"; break ;; esac
  done
  [[ -n "$syspy" ]] || { say "   no system Python 3.10 to 3.13 found (python3 is $(python3 --version 2>&1 || echo missing))"; return 1; }
  say "   using $syspy ($("$syspy" --version 2>&1))"
  rm -rf "$VENV_NEW"; WATCH_DIR="$VENV_NEW"
  local req="$DEST/requirements-pi-compat.txt"
  if find_uv || get_uv_online; then
    export UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120
    run_logged "Creating the environment" "$UVBIN" venv --python "$syspy" "$VENV_NEW" || return 1
    with_retries 3 "Installing libraries (several minutes)" "$UVBIN" pip install --python "$VENV_NEW/bin/python" \
        --no-cache --no-build "${UV_INDEX[@]}" -r "$req" || return 1
    # ultralytics asks for the desktop OpenCV; keep only the headless one (no libGL needed).
    "$UVBIN" pip uninstall --python "$VENV_NEW/bin/python" opencv-python opencv-python-headless >>"$LOG" 2>&1 || true
    "$UVBIN" pip install --python "$VENV_NEW/bin/python" --no-cache --no-build --no-deps opencv-python-headless >>"$LOG" 2>&1 || return 1
  else
    run_logged "Creating the environment" "$syspy" -m venv "$VENV_NEW" \
      || { say "   the system Python cannot make environments (Debian: the python3-venv package)"; return 1; }
    with_retries 3 "Installing libraries (several minutes)" "$VENV_NEW/bin/python" -m pip install \
        --no-cache-dir --disable-pip-version-check --only-binary=:all: "${EXTRA_INDEX[@]}" -r "$req" || return 1
    "$VENV_NEW/bin/python" -m pip uninstall -y opencv-python opencv-python-headless >>"$LOG" 2>&1 || true
    "$VENV_NEW/bin/python" -m pip install --no-cache-dir --no-deps --only-binary=:all: opencv-python-headless >>"$LOG" 2>&1 || return 1
  fi
  WATCH_DIR=""
}

# Which module failed, and its last error line (or the signal that stopped Python with no message).
# Sets PROBE_OUT and PROBE_RC for classify_failure.
explain_import_failure() {  # explain_import_failure PYTHON
  local py=$1 fail mod sig
  PROBE_OUT="$("$py" -X faulthandler -c "$IMPORT_PROBE" 2>&1)"; PROBE_RC=$?
  { echo "----- import probe (exit $PROBE_RC)"; echo "$PROBE_OUT"; } >>"$LOG"
  fail="$(grep -E '^FAIL ' <<<"$PROBE_OUT" | tail -n 1)"
  if [[ -n "$fail" ]]; then
    echo "      | module that failed: $(cut -d' ' -f2 <<<"$fail")"
    echo "      | its error: $(cut -d' ' -f3- <<<"$fail" | cut -c1-300)"
    return
  fi
  mod="$(grep -E '^TRY ' <<<"$PROBE_OUT" | tail -n 1 | cut -d' ' -f2)"
  if (( PROBE_RC == 0 )); then
    echo "      | each module imports on its own; only the combined check failed (full text in $LOG)"
  else
    if (( PROBE_RC >= 128 )); then sig="signal $(kill -l $((PROBE_RC - 128)) 2>/dev/null || echo $((PROBE_RC - 128)))"; else sig="exit code $PROBE_RC"; fi
    echo "      | Python stopped with no error message ($sig) while importing: ${mod:-(before the first module)}"
    grep -vE '^(TRY|OK) ' <<<"$PROBE_OUT" | grep -v '^[[:space:]]*$' | tail -n 3 | cut -c1-300 | sed 's/^/      | /'
  fi
}

# A system library is missing (e.g. libgomp1)? Install it with apt and say why; unrelated apt
# warnings never matter, only whether the install worked. Returns 0 when the imports now work.
# On failure FAIL_CLASS says why (classify_failure); the caller decides what to offer.
FAIL_CLASS=""
ensure_imports() {  # ensure_imports PYTHON
  local py=$1 out rc attempt lib pkg pkgs sudo=""
  [[ "$(id -u)" -ne 0 ]] && sudo="sudo"
  FAIL_CLASS=""
  for attempt in 1 2 3; do
    out="$("$py" -c "$IMPORT_CHECK" 2>&1)"; rc=$?
    if (( rc == 0 )); then echo "   $(tail -n 1 <<<"$out")"; return 0; fi
    { echo "----- import check (exit $rc)"; echo "$out"; } >>"$LOG"
    echo "   The libraries do not load:"
    explain_import_failure "$py"
    (( PROBE_RC > rc )) && rc=$PROBE_RC
    FAIL_CLASS="$(classify_failure "$out"$'\n'"$PROBE_OUT" "$rc")"
    case "$FAIL_CLASS" in
      missing_lib) ;;
      *) return 1 ;;   # CUDA build, page size, Python errors, crashes: after_failure explains
    esac
    lib="$(grep -oE 'lib[A-Za-z0-9_.+-]+\.so(\.[0-9]+)*: cannot open shared object file' <<<"$out"$'\n'"$PROBE_OUT" | head -n 1 | cut -d: -f1)"
    [[ -n "$lib" ]] || { echo "   A system library is too old or does not match (see the error above)."; return 1; }
    case "$lib" in
      libGL.so*|libGLdispatch*|libGLX*) pkg="libgl1" ;;
      libglib-2.0*|libgthread-2.0*|libgobject-2.0*) pkg="libglib2.0-0" ;;
      libgomp.so*) pkg="libgomp1" ;;
      libstdc++.so*) pkg="libstdc++6" ;;
      libgfortran.so*) pkg="libgfortran5" ;;
      libopenblas*) pkg="libopenblas0" ;;
      *) echo "   A system library is missing ($lib) and no automatic fix is known. Search for it with: apt-file search $lib"; return 1 ;;
    esac
    command -v apt-get >/dev/null 2>&1 || { echo "   $lib is missing; install the '$pkg' package with your system's package manager."; return 1; }
    echo "   The system library $lib is missing. Installing '$pkg' with apt (it may ask for your password)."
    pkgs="$pkg"
    if ! $sudo apt-get install -y $pkgs >>"$LOG" 2>&1; then
      # Unrelated repository warnings can make 'update' report an error; only the install matters.
      $sudo apt-get update >>"$LOG" 2>&1 || echo "   (apt reported warnings while updating; ignored)"
      $sudo apt-get install -y $pkgs >>"$LOG" 2>&1 || { echo "   Could not install $pkg. Run:  sudo apt install $pkg"; return 1; }
    fi
  done
  return 1
}

# After a failure, say what it means. The 4 KB kernel is offered only as the LAST resort: when the
# page size is above 4 KB AND the failure is a page-size message from the loader or a crash with no
# message. A CUDA build, a missing library or an ordinary Python error never leads there.
after_failure() {  # after_failure CLASS PYTHON FOLDER_TO_SCAN
  local cls=$1 py=$2 dir=$3
  case "$cls" in
    cuda) echo; echo "  $CUDA_EXPLAIN" ;;
    pagesize|pagesize_maybe)
      echo
      echo "   Checking the installed libraries for 16 KB memory page support:"
      if [[ -x "$py" && -d "$dir" && -f "$DEST/bridge/scripts/check_pagesize.py" ]]; then
        "$py" -I "$DEST/bridge/scripts/check_pagesize.py" --quiet --live "$DEST/bridge/config/live_modules.txt" "$dir" 2>&1 \
          | sed 's/^/      | /'
      fi
      if [[ "$cls" == pagesize_maybe ]]; then
        echo "   Python crashed with no error message and no other cause was found (no missing library,"
        echo "   no GPU build, no Python error), so the 16 KB memory pages are the remaining suspect."
      fi
      offer_4k_kernel ;;
    missing_lib) echo "   A system library is missing or too old (named above). This is not a memory page-size problem." ;;
    python) echo "   This is a Python error (the module and its error line are above), not a memory page-size problem." ;;
    crash) echo "   Python crashed with no error message while importing the module named above." ;;
  esac
}

next_step() {  # what to do, for fail(), after after_failure explained CLASS
  case "$1" in
    cuda) echo "copy the latest SmartTraffic folder from the pendrive and run bash setup.sh again." ;;
    pagesize|pagesize_maybe) echo "follow the steps above (switch to the 4 KB kernel and restart the Pi), then run bash setup.sh again." ;;
    *) echo "run bash setup.sh again; if it repeats, run bash doctor.sh and send a photo of the screen." ;;
  esac
}

step "Python environment"
NEED_BUILD=1
if [[ -x "$VENV/bin/python" && -f "$VENV/.smarttraffic-stamp" && "$(cat "$VENV/.smarttraffic-stamp" 2>/dev/null)" == "$WANT_STAMP" ]] \
   && env_works "$VENV/bin/python"; then
  say "   the existing environment is complete and up to date: kept"
  NEED_BUILD=0; MODE="exact"
fi
if (( NEED_BUILD )); then
  if (( FREE_BEFORE_CLEAN )); then rm -rf "$VENV"; fi
  rm -rf "$VENV_NEW"
  if ! (( OFFLINE )) && ! net_ok; then
    fail "no internet connection, and this folder has no offline install files." \
"connect the Raspberry Pi to the internet and run bash setup.sh again.
      Ethernet: plug in the cable.
      Wi-Fi: click the Wi-Fi icon on the desktop, or in a terminal:
         nmcli device wifi list
         nmcli device wifi connect \"NETWORK NAME\" password \"PASSWORD\"
      Then check with: ping -c 1 pypi.org"
  fi
  BUILT=0
  if (( OFFLINE )); then
    if build_offline; then BUILT=1; MODE="exact"; else say "   the offline install did not work:"; tail_log 6; fi
  fi
  if (( ! BUILT )) && build_online; then BUILT=1; MODE="exact"; elif (( ! BUILT )); then [[ -s "$LOG" ]] && tail_log 6; fi
  if (( ! BUILT )); then
    if build_compat; then
      BUILT=1; MODE="compat"
      echo
      warn "installed with the system Python and library VERSION RANGES, not the exact tested versions."
      warn "The model's decisions may differ slightly from the laptop's. For identical decisions run"
      warn "bash setup.sh again with internet or with the offline folder from the pendrive."
    else
      tail_log 10
      fail "the Python libraries could not be installed." \
"check the internet connection (Wi-Fi: nmcli device wifi connect \"NAME\" password \"PASSWORD\") and run bash setup.sh again;
      it continues where it stopped. If it fails again, run bash doctor.sh and send a photo of the screen."
    fi
  fi
  WANT_STAMP="$MODE $REQ_HASH"
  [[ "$MODE" == "compat" ]] && WANT_STAMP="compat $(sha256sum requirements-pi-compat.txt | cut -c1-16)"

  step "Checking the new environment"
  if ! ensure_imports "$VENV_NEW/bin/python"; then
    after_failure "$FAIL_CLASS" "$VENV_NEW/bin/python" "$VENV_NEW"
    rm -rf "$VENV_NEW"
    fail "the libraries installed but do not load (details above)." "$(next_step "$FAIL_CLASS")"
  fi
  # Swap in. Scripts inside a venv carry its path, so repoint them at the final folder.
  echo "$WANT_STAMP" > "$VENV_NEW/.smarttraffic-stamp"
  rm -rf "$DEST/.venv.old"
  [[ -d "$VENV" ]] && mv "$VENV" "$DEST/.venv.old"
  mv "$VENV_NEW" "$VENV"
  grep -rIl --exclude-dir=site-packages -e ".venv.new" "$VENV/bin" "$VENV/pyvenv.cfg" 2>/dev/null | while read -r f; do sed -i "s#/\.venv\.new#/.venv#g" "$f"; done
  rm -rf "$DEST/.venv.old"
  say "   environment ready ($MODE)"
else
  step "Checking the environment"
  if ! ensure_imports "$VENV/bin/python"; then
    after_failure "$FAIL_CLASS" "$VENV/bin/python" "$VENV"
    case "$FAIL_CLASS" in
      pagesize|pagesize_maybe|cuda) fail "the existing environment does not load." "$(next_step "$FAIL_CLASS")" ;;
      *) fail "the existing environment does not load." "delete the folder $VENV and run bash setup.sh again." ;;
    esac
  fi
fi
PY="$VENV/bin/python"

# ---------------------------------------------------------------- 5. self-test
step "Self-test: starting the backend for 10 seconds"
export PYTHONDONTWRITEBYTECODE=1
for d in bridge/out/live_*; do [[ -d "$d" ]] && echo "$d" >> run/.before_selftest; done
PORT_TEST="$(next_free_port 18000)"
st_launch run/selftest.log "$PY" bridge/server/run.py --host 127.0.0.1 --port "$PORT_TEST"
SPID=$ST_PID
STATE="down"
for ((i = 0; i < 300; i++)); do   # a cold start from an SD card can take minutes
  kill -0 "$SPID" 2>/dev/null || break
  STATE="$(server_state "$PY" "$PORT_TEST")"
  [[ "$STATE" == "down" ]] || break
  sleep 1
done
OK=0
if [[ "$STATE" != "down" ]]; then
  OK=1
  for ((i = 0; i < 10; i++)); do
    sleep 1
    kill -0 "$SPID" 2>/dev/null || { OK=0; break; }
    [[ "$(server_state "$PY" "$PORT_TEST")" == "error" ]] && { OK=0; break; }
  done
fi
SELFTEST_LOG="$(tail -n 15 run/selftest.log 2>/dev/null)"
SELF_RC=0
if ! kill -0 "$SPID" 2>/dev/null; then wait "$SPID" 2>/dev/null; SELF_RC=$?; fi   # the real exit code, if it stopped
kill_group "$SPID"
if [[ -d bridge/out ]]; then
  for d in bridge/out/live_*; do
    [[ -d "$d" ]] && ! grep -qxF "$d" run/.before_selftest 2>/dev/null && rm -rf "$d"
  done
fi
rm -f run/.before_selftest
if (( ! OK )); then
  grep -v '^[[:space:]]*$' <<<"$SELFTEST_LOG" | cut -c1-300 | sed 's/^/      | /'
  (( SELF_RC >= 128 )) && echo "      | the backend was stopped by signal $(kill -l $((SELF_RC - 128)) 2>/dev/null || echo $((SELF_RC - 128)))"
  SELF_CLASS="$(classify_failure "$(tail -n 60 run/selftest.log 2>/dev/null)" "$SELF_RC")"
  after_failure "$SELF_CLASS" "$PY" "$VENV"
  fail "the backend did not start correctly (details above)." "$(next_step "$SELF_CLASS")"
fi
say "   the backend started and ran without errors"

echo "ok $(date '+%Y-%m-%d %H:%M:%S')" > "$VENV/.smarttraffic-ok"
echo
echo "Setup complete. Run: bash start.sh"
[[ "$SRC" != "$DEST" ]] && echo "(in $DEST; the pendrive can be unplugged now)"
exit 0
