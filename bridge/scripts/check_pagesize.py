"""Will these Linux libraries load on a Raspberry Pi 5 (16 KB memory pages)? Standard library only.

    python check_pagesize.py [--live LIST] [--all-live] [--json OUT] [--quiet] TARGET...

TARGET: a wheel (.whl), a folder of wheels, an installed folder (.venv, .python), a .tar.gz
(the standalone Python) or a single ELF file (uv). Wheels and tarballs are unpacked (ELF files
only) into a temporary folder and read from there.

Three checks, for every ELF file (Linux binary or shared library):
  1. alignment   every PT_LOAD segment needs p_align >= 0x4000 (16 KB), or the 16 KB kernel
                 cannot map it ("ELF load command address/offset not page-aligned").
  2. resolved    every DT_NEEDED library must be in the scanned set or be a base system library
                 (glibc, libstdc++, libgcc_s, libz; on Linux also anything `ldconfig -p` knows).
  3. CPU build   torch must be the CPU build: a CUDA build (torch.version.cuda set, "+cu" in the
                 wheel name, or a need for libcudart/libcublas/...) cannot import without ~3 GB of
                 nvidia libraries and fails on the Pi with "libcudart.so.*[0-9] not found".
The live path is what the live server really loads: the compiled modules listed in LIST (default
bridge/config/live_modules.txt, made by trace_live_imports.py), everything they need through
DT_NEEDED, and the standalone Python and uv themselves (except Tcl/Tk). Problems outside the live
path are reported as notes only. --all-live treats every file as live.

Exit code (bit mask): 0 all good; 1 a live-path library is not 16 KB aligned; 2 a live-path library
needs a library that is not there, or torch is a CUDA build.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

PAGE_16K = 0x4000
PT_LOAD, PT_DYNAMIC = 1, 2
DT_NULL, DT_NEEDED, DT_STRTAB, DT_STRSZ, DT_SONAME = 0, 1, 5, 10, 14
SYSTEM_LIBS = re.compile(r"^(libc|libm|libdl|librt|libpthread|libutil|libresolv|libcrypt|libnsl|libanl|"
                         r"libstdc\+\+|libgcc_s|libz|libmvec|libatomic)\.so(\.\d+)*$|^ld-linux[-\w.]*\.so(\.\d+)*$")
CUDA_LIBS = re.compile(r"^lib(cuda|cudart|cublas|cublasLt|cudnn|cufft|curand|cusolver|cusparse|cusparseLt|"
                       r"nccl|nvrtc|nvJitLink|cupti|cufile|nvshmem_host|nvToolsExt)\.so")
NOT_LIVE = re.compile(r"(^|/)(_tkinter\.|libtcl|libtk|libtcl9tk|itcl|thread\d|tk\d|tcl\d)", re.I)
SUFFIX = re.compile(r"(\.cpython-\d+[^./]*|\.abi3)?\.so(\.\d+)*$")
DEFAULT_LIVE = Path(__file__).resolve().parents[1] / "config" / "live_modules.txt"


# ---- ELF reading ---------------------------------------------------------------------------
def read_elf(path: Path) -> dict | None:
    """p_align of each PT_LOAD segment, DT_NEEDED and DT_SONAME. None if not an ELF file."""
    with open(path, "rb") as f:
        ident = f.read(16)
        if len(ident) < 16 or ident[:4] != b"\x7fELF":
            return None
        if ident[4] != 2:
            return {"error": "32-bit ELF", "aligns": [], "needed": [], "soname": None}
        e = "<" if ident[5] == 1 else ">"
        hdr = f.read(48)
        e_type, e_machine = struct.unpack_from(e + "HH", hdr, 0)
        phoff, = struct.unpack_from(e + "Q", hdr, 16)
        phentsize, phnum = struct.unpack_from(e + "HH", hdr, 38)
        f.seek(phoff)
        ph = f.read(phentsize * phnum)
        loads, dyn = [], None
        for i in range(phnum):
            p = struct.unpack_from(e + "IIQQQQQQ", ph, i * phentsize)
            if p[0] == PT_LOAD:
                loads.append(p)
            elif p[0] == PT_DYNAMIC:
                dyn = p
        needed, soname = [], None
        if dyn:
            f.seek(dyn[2])
            raw = f.read(dyn[5])
            ents = []
            for off in range(0, len(raw) - 15, 16):
                tag, val = struct.unpack_from(e + "qQ", raw, off)
                if tag == DT_NULL:
                    break
                ents.append((tag, val))
            strtab = next((v for t, v in ents if t == DT_STRTAB), None)
            strsz = next((v for t, v in ents if t == DT_STRSZ), 0)
            stroff = next((strtab - p[3] + p[2] for p in loads if strtab is not None and p[3] <= strtab < p[3] + p[5]), None)
            if stroff is not None and strsz:
                f.seek(stroff)
                strs = f.read(strsz)

                def s(o: int) -> str:
                    return strs[o:strs.index(b"\0", o)].decode("utf-8", "replace")
                needed = [s(v) for t, v in ents if t == DT_NEEDED]
                soname = next((s(v) for t, v in ents if t == DT_SONAME), None)
        return {"machine": e_machine, "type": e_type, "aligns": sorted({p[7] for p in loads}),
                "needed": needed, "soname": soname}


def is_elf(head: bytes) -> bool:
    return head[:4] == b"\x7fELF"


# ---- collecting files ----------------------------------------------------------------------
class Item:
    """One ELF file. rel: path inside site-packages (wheels, venvs) or None (Python build, uv)."""
    def __init__(self, source: str, name: str, rel: str | None, info: dict, always_live: bool):
        self.source, self.name, self.rel, self.info, self.always_live = source, name, rel, info, always_live
        self.base = name.rsplit("/", 1)[-1]
        self.live = False

    @property
    def min_align(self) -> int | None:
        return min(self.info["aligns"]) if self.info.get("aligns") else None


def scan_wheel(whl: Path, tmp: Path, items: list[Item], notes: list[str]) -> None:
    dest = Path(tempfile.mkdtemp(dir=tmp))
    with zipfile.ZipFile(whl) as z:
        for n in z.namelist():
            if n.endswith("/"):
                continue
            with z.open(n) as f:
                if not is_elf(f.read(4)):
                    continue
            p = dest / f"{len(items)}.elf"
            with z.open(n) as src, open(p, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            info = read_elf(p)
            p.unlink()
            if info:
                items.append(Item(whl.name, n, n, info, False))
        if whl.name.startswith("torch-"):
            ver = next((n for n in z.namelist() if n == "torch/version.py"), None)
            if ver:
                torch_build(z.read(ver).decode("utf-8", "replace"), whl.name, notes)
    shutil.rmtree(dest, ignore_errors=True)


def scan_tar(tgz: Path, tmp: Path, items: list[Item]) -> None:
    dest = Path(tempfile.mkdtemp(dir=tmp))
    with tarfile.open(tgz) as t:
        for m in t:
            if not m.isfile():
                continue
            f = t.extractfile(m)
            if f is None or not is_elf(f.read(4)):
                continue
            f = t.extractfile(m)
            p = dest / "x.elf"
            with open(p, "wb") as out:
                shutil.copyfileobj(f, out, 1 << 20)
            info = read_elf(p)
            if info:
                items.append(Item(tgz.name, m.name, None, info, not NOT_LIVE.search(m.name)))
    shutil.rmtree(dest, ignore_errors=True)


def scan_dir(root: Path, items: list[Item], notes: list[str]) -> None:
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in files:
            p = Path(dirpath) / fn
            if p.is_symlink() or not p.is_file():
                continue
            if fn == "version.py" and p.parent.name == "torch":
                torch_build(p.read_text(encoding="utf-8", errors="replace"), str(p), notes)
                continue
            try:
                with open(p, "rb") as f:
                    if not is_elf(f.read(4)):
                        continue
                info = read_elf(p)
            except OSError:
                continue
            if not info:
                continue
            parts = p.relative_to(root).as_posix().split("/")
            rel = None
            if "site-packages" in parts:
                rel = "/".join(parts[parts.index("site-packages") + 1:])
            name = p.relative_to(root).as_posix()
            items.append(Item(root.name, name, rel, info, rel is None and not NOT_LIVE.search(name)))


CUDA_BUILDS: list[str] = []


def torch_build(version_py: str, where: str, notes: list[str]) -> None:
    m = re.search(r"^cuda[^=\n]*=\s*['\"]([^'\"]+)['\"]", version_py, re.M)
    v = re.search(r"^__version__\s*=\s*['\"]([^'\"]+)['\"]", version_py, re.M)
    if m:
        CUDA_BUILDS.append(f"{where}: torch {v.group(1) if v else '?'} is a CUDA {m.group(1)} build (needs the CPU build, '+cpu')")


def system_sonames() -> set[str]:
    if not sys.platform.startswith("linux"):
        return set()
    try:
        out = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        try:
            out = subprocess.run(["/sbin/ldconfig", "-p"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return set()
    return {ln.strip().split(" ", 1)[0] for ln in out.splitlines()[1:] if ln.strip()}


# ---- main ----------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+")
    ap.add_argument("--live", default=str(DEFAULT_LIVE), help="live-path module list")
    ap.add_argument("--all-live", action="store_true", help="treat every file as live")
    ap.add_argument("--json", help="write every ELF file's details here")
    ap.add_argument("--quiet", action="store_true", help="print only problems and the summary")
    a = ap.parse_args(argv)
    CUDA_BUILDS.clear()

    items: list[Item] = []
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="pagesize_") as tmpd:
        tmp = Path(tmpd)
        for t in a.targets:
            p = Path(t)
            if not p.exists():
                print(f"check_pagesize: {t} does not exist", file=sys.stderr)
                return 2
            if p.is_dir():
                wheels = sorted(p.glob("*.whl"))
                if wheels:
                    for w in wheels:
                        scan_wheel(w, tmp, items, notes)
                else:
                    scan_dir(p, items, notes)
            elif p.suffix == ".whl":
                scan_wheel(p, tmp, items, notes)
            elif p.name.endswith((".tar.gz", ".tgz")):
                scan_tar(p, tmp, items)
            else:
                info = read_elf(p)
                if info:
                    items.append(Item(p.name, p.name, None, info, True))
        for t in a.targets:
            if "+cu" in Path(t).name and Path(t).name.startswith("torch"):
                CUDA_BUILDS.append(f"{Path(t).name}: a CUDA build of torch")

    # Live path: listed modules + their DT_NEEDED closure (+ Python build and uv).
    live_list: set[str] = set()
    if not a.all_live and Path(a.live).is_file():
        live_list = {ln.strip() for ln in Path(a.live).read_text(encoding="utf-8").splitlines()
                     if ln.strip() and not ln.startswith("#")}
    elif not a.all_live:
        notes.append(f"no live-path list ({a.live}): every file counts as live")
        a.all_live = True
    by_base: dict[str, list[Item]] = {}
    for it in items:
        by_base.setdefault(it.base, []).append(it)
    stems = {}
    for it in items:
        if it.rel:
            stems.setdefault(SUFFIX.sub("", it.rel), []).append(it)
    queue = [it for it in items if a.all_live or it.always_live]
    absent = []
    for s in sorted(live_list):
        if s in stems:
            queue += stems[s]
        else:
            absent.append(s)
    if absent:
        notes.append(f"{len(absent)} of {len(live_list)} live modules are not in the scanned files "
                     f"(normal when only part of the package is scanned): {', '.join(absent[:4])}"
                     + (" ..." if len(absent) > 4 else ""))
    while queue:
        it = queue.pop()
        if it.live:
            continue
        it.live = True
        for n in it.info.get("needed", []):
            queue += by_base.get(n.rsplit("/", 1)[-1], [])

    sysl = system_sonames()
    misaligned = [it for it in items if it.min_align is not None and it.min_align < PAGE_16K]
    unresolved: list[tuple[Item, str]] = []
    for it in items:
        for n in it.info.get("needed", []):
            b = n.rsplit("/", 1)[-1]   # a path-style entry ($ORIGIN/../lib/x.so) is found by its file name
            if b not in by_base and not SYSTEM_LIBS.match(b) and b not in sysl:
                unresolved.append((it, n))
    cuda_needs = sorted({n for it, n in unresolved if it.live and CUDA_LIBS.match(n)})

    code = 0
    live_mis = [it for it in misaligned if it.live]
    live_unres = [(it, n) for it, n in unresolved if it.live]
    if not a.quiet:
        print(f"{len(items)} ELF files from {len({it.source for it in items})} sources; "
              f"{sum(it.live for it in items)} on the live path")
    if misaligned:
        print(f"\nNot 16 KB aligned (p_align < 0x4000): {len(misaligned)}")
        print(f"  {'live':4s}  {'p_align':>8s}  {'source':42s}  file")
        for it in sorted(misaligned, key=lambda x: (not x.live, x.source, x.name)):
            print(f"  {'YES' if it.live else 'no':4s}  {hex(it.min_align):>8s}  {it.source[:42]:42s}  {it.name}")
    if live_unres:
        print(f"\nLive-path libraries needing a library that is not there: {len(live_unres)}")
        for it, n in sorted(live_unres, key=lambda x: (x[1], x[0].name)):
            print(f"  {n:28s} needed by {it.source[:40]} {it.name}")
    if CUDA_BUILDS or cuda_needs:
        print("\nCUDA (GPU) build found, which cannot run on a Raspberry Pi:")
        for c in CUDA_BUILDS:
            print(f"  {c}")
        if cuda_needs:
            print(f"  missing NVIDIA libraries: {', '.join(cuda_needs)}")
    other = [(it, n) for it, n in unresolved if not it.live]
    if other and not a.quiet:
        print(f"\nNote: {len(other)} missing-library references outside the live path (not loaded by the server), e.g. "
              + ", ".join(sorted({n for _, n in other}))[:200])
    for n in notes:
        if not a.quiet or "CUDA" in n:
            print(f"Note: {n}")
    if live_mis:
        code |= 1
    if live_unres or CUDA_BUILDS:
        code |= 2
    print(f"\nRESULT: {len(live_mis)} live-path libraries not 16 KB aligned, {len(live_unres)} unresolved on the live path, "
          f"torch {'CUDA build' if CUDA_BUILDS else 'CPU build or absent'} -> "
          + ("OK" if code == 0 else "PROBLEMS") + f" (exit {code})")
    if a.json:
        Path(a.json).write_text(json.dumps([{"source": it.source, "file": it.name, "live": it.live,
                                             "p_align": it.info.get("aligns"), "needed": it.info.get("needed"),
                                             "soname": it.info.get("soname")} for it in items], indent=1), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
