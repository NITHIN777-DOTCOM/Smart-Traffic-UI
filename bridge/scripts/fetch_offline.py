"""Laptop-side helper for make_pendrive.ps1: download the Pi's offline install files.

    bridge/.venv/Scripts/python bridge/scripts/fetch_offline.py CACHE_DIR REQUIREMENTS_FILE

Fills CACHE_DIR (reused between builds) with what setup.sh needs to install with no internet:
  wheels/                        every library of REQUIREMENTS_FILE as a Python 3.11 aarch64 wheel
  uv-aarch64                     the uv binary (Linux aarch64)
  python-3.11-aarch64.tar.gz     standalone CPython 3.11 (python-build-standalone, install_only_stripped)
Wheels are fetched with `pip download` from PyPI plus PyTorch's CPU index (torch/torchvision are
pinned as +cpu builds: PyPI's aarch64 torch is a CUDA build that cannot import on a Pi); pip checks
their hashes against the index. Wheels in the cache that are no longer pinned are removed. The two tarballs
are checked against the SHA-256 their release publishes. Nothing is ever executed here.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

UV_VERSION = "0.12.13"   # the version tested on the laptop
TORCH_CPU_INDEX = "https://download.pytorch.org/whl/cpu"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "smart-traffic-build"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def download(url: str, dest: Path, sha256: str | None) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    req = urllib.request.Request(url, headers={"User-Agent": "smart-traffic-build"})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
    if sha256 and h.hexdigest() != sha256.lower():
        tmp.unlink()
        raise SystemExit(f"checksum mismatch for {url}")
    tmp.replace(dest)


def fetch_wheels(cache: Path, req_file: Path) -> None:
    wheels = cache / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    plats = [f"--platform={p}" for p in
             ("manylinux_2_28_aarch64", "manylinux_2_17_aarch64", "manylinux2014_aarch64", "linux_aarch64")]
    cmd = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--no-deps",
           "--only-binary=:all:", "--implementation=cp", "--python-version=3.11", "--abi=cp311",
           "--extra-index-url", TORCH_CPU_INDEX, *plats, "-d", str(wheels), "-r", str(req_file)]
    print("[offline] pip download (aarch64, cp311)")
    subprocess.run(cmd, check=True)
    prune(wheels, req_file)


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def prune(wheels: Path, req_file: Path) -> None:
    """Delete cached wheels that are not an exact pin of req_file (e.g. the old CUDA torch)."""
    pins = set()
    for line in req_file.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" in line:
            name, ver = line.split("==", 1)
            pins.add((norm(name), ver.strip()))
    for w in sorted(wheels.glob("*.whl")):
        name, ver = w.name.split("-")[:2]
        if (norm(name), ver) not in pins:
            print(f"[offline] removing {w.name} (not pinned in {req_file.name})")
            w.unlink()


def fetch_uv(cache: Path) -> None:
    dest = cache / "uv-aarch64"
    if dest.exists():
        return
    name = "uv-aarch64-unknown-linux-gnu.tar.gz"
    base = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/"
    sha = get(base + name + ".sha256").decode().split()[0]
    tgz = cache / name
    print(f"[offline] uv {UV_VERSION}")
    download(base + name, tgz, sha)
    with tarfile.open(tgz) as t:
        member = next(m for m in t.getmembers() if m.isfile() and m.name.endswith("/uv"))
        with t.extractfile(member) as src, open(dest, "wb") as out:
            shutil.copyfileobj(src, out)
    tgz.unlink()


def fetch_python(cache: Path) -> None:
    dest = cache / "python-3.11-aarch64.tar.gz"
    if dest.exists():
        return
    rel = json.loads(get("https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"))
    pat = re.compile(r"^cpython-3\.11\.\d+\+\d+-aarch64-unknown-linux-gnu-install_only_stripped\.tar\.gz$")
    asset = next(a for a in rel["assets"] if pat.match(a["name"]))
    sums = get(next(a for a in rel["assets"] if a["name"] == "SHA256SUMS")["browser_download_url"]).decode()
    sha = next(l.split()[0] for l in sums.splitlines() if l.split()[-1] == asset["name"])
    print(f"[offline] {asset['name']}")
    download(asset["browser_download_url"], dest, sha)


def main() -> int:
    cache = Path(sys.argv[1])
    cache.mkdir(parents=True, exist_ok=True)
    fetch_wheels(cache, Path(sys.argv[2]))
    fetch_uv(cache)
    fetch_python(cache)
    total = sum(f.stat().st_size for f in cache.rglob("*") if f.is_file())
    print(f"[offline] cache ready: {total / 2**20:.0f} MB in {cache}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
