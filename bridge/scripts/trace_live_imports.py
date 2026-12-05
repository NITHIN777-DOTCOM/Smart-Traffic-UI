"""Record which compiled modules the live server really loads (input for check_pagesize.py).

    bridge/.venv/Scripts/python bridge/scripts/trace_live_imports.py [--seconds 90] [--port 8010]

Runs bridge/server/run.py (Pi preset, 127.0.0.1) in this process, lets it make decisions for
--seconds, then writes bridge/config/live_modules.txt and exits. Each line is a compiled Python
module as a path inside site-packages without its platform suffix (torch/_C, cv2/cv2, ...), so the
same list matches the Linux aarch64 files (torch/_C.cpython-311-aarch64-linux-gnu.so). Found both
in sys.modules and in the process's memory maps (torchvision's ops are loaded with ctypes, not import).
Native libraries those modules need are added by check_pagesize.py from their DT_NEEDED entries.
"""
from __future__ import annotations

import argparse
import os
import re
import runpy
import sys
import sysconfig
import threading
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
OUT = BRIDGE / "config" / "live_modules.txt"
# Loaded with ctypes before any module (torch/__init__.py's _load_global_deps); skipped on Windows,
# so it never shows up in a laptop trace, but on Linux it is the first thing `import torch` opens.
LINUX_ONLY = ["torch/lib/libtorch_global_deps"]
SUFFIX = re.compile(r"(\.cp\d+-win_amd64|\.cpython-\d+[^.]*|\.abi3)?\.(pyd|so)$", re.I)


# Windows-only modules and their Linux counterparts.
LINUX_NAME = {"psutil/_psutil_windows": ["psutil/_psutil_linux"]}  # psutil 7: one module on Linux


def stem(path: str, roots: list[str]) -> str | None:
    """site-packages-relative path without the platform suffix, original case kept."""
    a = os.path.abspath(path)
    for r in roots:
        if os.path.normcase(a).startswith(os.path.normcase(r) + os.sep):
            rel = a[len(r) + 1:].replace(os.sep, "/")
            return SUFFIX.sub("", rel) if SUFFIX.search(rel) else None
    return None


def dump() -> None:
    roots = sorted({os.path.abspath(sysconfig.get_paths()[k]) for k in ("purelib", "platlib")})
    found: set[str] = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if f and (s := stem(f, roots)):
            found.add(s)
    try:
        import psutil
        for mm in psutil.Process().memory_maps():
            if (s := stem(mm.path, roots)) and mm.path.lower().endswith((".pyd", ".so")):
                found.add(s)
    except Exception as e:  # noqa: BLE001
        print(f"[trace] memory maps unavailable ({e}); sys.modules only", flush=True)
    for win, lin in LINUX_NAME.items():
        if win in found:
            found.discard(win)
            found.update(lin)
    lines = sorted(found | set(LINUX_ONLY))
    OUT.write_text("# Compiled modules loaded by the live server (bridge/scripts/trace_live_imports.py, Pi preset).\n"
                   "# Paths inside site-packages without the platform suffix. Used by check_pagesize.py.\n"
                   + "\n".join(lines) + "\n", encoding="utf-8")
    print(f"[trace] {len(lines)} compiled modules -> {OUT}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=90)
    ap.add_argument("--port", type=int, default=8010)
    a = ap.parse_args()
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"   # run.py would otherwise re-exec itself
    sys.dont_write_bytecode = True

    def finish():
        dump()
        os._exit(0)
    threading.Timer(a.seconds, finish).start()
    sys.argv = [str(BRIDGE / "server" / "run.py"), "--host", "127.0.0.1", "--port", str(a.port), "--preset", "pi"]
    runpy.run_path(sys.argv[0], run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
