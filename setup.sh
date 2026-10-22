#!/usr/bin/env bash
# One-time setup on the Raspberry Pi (needs internet). Run it from the pendrive:
#
#   bash setup.sh
#
# Copies this folder to ~/SmartTraffic (Python environments do not work from a FAT32/exFAT
# pendrive, and the card is faster), creates a Python environment there and installs the
# libraries in requirements-pi.txt. Afterwards: cd ~/SmartTraffic && bash start.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="${SMART_TRAFFIC_HOME:-$HOME/SmartTraffic}"

fail() { echo; echo "SETUP STOPPED: $*" >&2; exit 1; }

echo "== Checking this computer"
arch="$(uname -m)"
bits="$(getconf LONG_BIT 2>/dev/null || echo unknown)"
if [[ "$arch" != "aarch64" && "$arch" != "arm64" ]] || [[ "$bits" != "64" ]]; then
  fail "this needs 64-bit Raspberry Pi OS (found: $arch, ${bits}-bit). Install 'Raspberry Pi OS (64-bit)' with Raspberry Pi Imager, then run setup.sh again."
fi
PY=""
for candidate in python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && [[ "$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])')" == "3.11" ]]; then
    PY="$(command -v "$candidate")"; break
  fi
done
[[ -n "$PY" ]] || fail "Python 3.11 was not found (Raspberry Pi OS Bookworm includes it). Found: $(python3 --version 2>&1 || echo none)."
"$PY" -c "import venv, ensurepip" 2>/dev/null || fail "Python's venv module is missing. Run: sudo apt install python3-venv   then run setup.sh again."
echo "   64-bit OS, $("$PY" --version)"

free_kb="$(df -Pk "$HOME" | awk 'NR==2 {print $4}')"
if [[ -n "$free_kb" && "$free_kb" -lt 4000000 ]]; then
  fail "less than 4 GB free in $HOME ($((free_kb / 1024)) MB). Free some space, then run setup.sh again."
fi

echo "== Copying the package to $DEST"
mkdir -p "$DEST"
if [[ "$(cd "$DEST" && pwd)" != "$SRC" ]]; then
  # Everything except an old environment or run folder; a previous ~/SmartTraffic is updated in place.
  tar -C "$SRC" --exclude=./.venv --exclude=./run -cf - . | tar -C "$DEST" -xf -
else
  echo "   (already running from $DEST)"
fi
cd "$DEST"

echo "== Creating the Python environment (.venv)"
[[ -x .venv/bin/python ]] || "$PY" -m venv .venv

echo "== Installing libraries (several minutes; about 1 GB to download)"
if ! .venv/bin/python -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-pi.txt; then
  fail "installing the libraries failed. Check the internet connection (open any web page), then run setup.sh again; it continues where it stopped."
fi

echo "== Checking the installation"
if ! .venv/bin/python -c "import cv2, torch, ultralytics, fastapi, uvicorn" 2>/tmp/smarttraffic_check.log; then
  if grep -q "libGL" /tmp/smarttraffic_check.log; then
    fail "a system library is missing (Raspberry Pi OS Lite). Run: sudo apt install libgl1 libglib2.0-0   then run setup.sh again."
  fi
  cat /tmp/smarttraffic_check.log >&2
  fail "the libraries installed but do not load (details above)."
fi

echo
echo "Setup finished. To start Smart Traffic:"
echo "   cd $DEST && bash start.sh"
