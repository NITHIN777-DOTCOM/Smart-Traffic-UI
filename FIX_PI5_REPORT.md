# Raspberry Pi 5 fix report

Branch `fix/pi5-pagesize` (from `feat/pi-robust`), not pushed. `engine/` untouched. The user
steps are still `bash setup.sh` then `bash start.sh`.

## What really broke on the Pi 5

**It was not the 16 KB page size. It was the PyTorch build.** PyPI's aarch64 `torch==2.14.1` is a
**CUDA 13 build** (`torch.version.__version__ == '2.14.1+cu130'`). The old `requirements-pi.txt`
assumed that PyPI's aarch64 wheel was CPU-only, and it is not (PHASE2_REPORT.md and
PI_COMPAT_REPORT.md say so too, and both are wrong on this point). Its `libtorch_cpu.so`
needs `libcupti.so.13` and `libcudart.so.13`, and its other libraries need 13 more NVIDIA
libraries. `setup.sh` installs with `--no-deps`, so none of them were there. `import torch`
therefore fails on **every** aarch64 Linux machine, a Pi 4 with 4 KB pages included.

**Where the "libcudart" message comes from:** `torch/__init__.py`, `_load_global_deps()`.
`ctypes.CDLL(libtorch_global_deps.so)` fails with an OSError that names a CUDA library. Then
`_preload_cuda_deps()` looks for the NVIDIA wheels on `sys.path` and raises
`ValueError: libcudart.so.*[0-9] not found in the system path [...]` (line 346). The text
`libcudart.so.*[0-9]` is a glob pattern, not a version, which is why it looked like "9.0-9.0".

**Why the page-size message appeared, and why the detail line was empty:**
- The old `looks_like_page_size` called anything a page-size problem on a system with pages
  above 4 KB if it crashed, exited with code 128 or more, or printed "Segmentation fault".
- The self-test passed a hard-coded exit code of `139`. On a Pi 5, **any** self-test failure
  therefore printed the page-size fix.
- The detail line came from `echo "$out" | tail -n 8 | sed 's/^/| /'`. That prints a lone `|`
  when the output is empty or ends in blank lines.
- I can't rebuild the exact sequence on that Pi without its `~/SmartTraffic/setup.log`.

## Step 1: the scan (every ELF file in the aarch64 offline files)

The scanner is `bridge/scripts/check_pagesize.py` and uses only the standard library. It unpacks
the ELF files from each wheel and from the Python tarball into a temporary folder, then reads the
PT_LOAD `p_align` values, `DT_NEEDED` and `DT_SONAME`. readelf gave the same values on spot checks.

**Old wheelhouse** (PyPI torch): 312 ELF files from 57 wheels, Python 3.11 and uv.

| Check | Result |
|---|---|
| `p_align < 0x4000` | **0 files**: all 312 are `0x10000` (64 KB) |
| jemalloc / tcmalloc inside | none. `libc10.so` contains mimalloc, which reads the page size at runtime |
| Unresolved `DT_NEEDED` on the live path | **22**: `libcudart.so.13` (libtorch_global_deps, libtorch_cpu, libtorch_python, torchvision/_C_stable), `libcupti.so.13` (libtorch_cpu), `libcudnn.so.9`, `libnccl.so.2`, `libcufile.so.0` (libtorch_python), and libtorch_cuda's `libcublas(Lt)`, `libcufft`, `libcurand`, `libcusparse(Lt)`, `libnvrtc`, `libnvshmem_host` |
| torch build | `2.14.1+cu130` (CUDA) |

There are no alignment culprits, so the requested table (wheel, file, p_align, imported by the
live path?) has **no rows**. The culprits by the other check:

| Wheel | File | p_align | Live path imports it? | Problem |
|---|---|---|---|---|
| torch-2.14.1 (PyPI) | torch/lib/libtorch_global_deps.so | 0x10000 | yes (first thing `import torch` opens) | needs libcudart.so.13 |
| torch-2.14.1 (PyPI) | torch/lib/libtorch_cpu.so | 0x10000 | yes (through torch/_C) | needs libcudart.so.13, libcupti.so.13 |
| torch-2.14.1 (PyPI) | torch/lib/libtorch_python.so | 0x10000 | yes (torch/_C) | needs libcudart, libcudnn, libnccl, libcufile |
| torch-2.14.1 (PyPI) | torch/lib/libtorch_cuda.so, libc10_cuda.so, libtorch_nvshmem.so | 0x10000 | yes (pulled in by libtorch_cpu/_python) | 11 NVIDIA libraries |
| torchvision-0.29.1 (PyPI) | torchvision/_C_stable.so | 0x10000 | yes (torchvision ops) | needs libcudart.so.13 |

**What "live path" means:** `bridge/scripts/trace_live_imports.py` ran the live server (Pi preset)
for 100 s and recorded every compiled module it loaded, from `sys.modules` and from the
process's memory maps. That gave **109 modules**, saved in `bridge/config/live_modules.txt`.
The scanner adds `torch/lib/libtorch_global_deps` (Linux-only, loaded with ctypes) and
everything those modules need through `DT_NEEDED`. It also counts the standalone Python and uv,
except Tcl/Tk. scikit-learn, matplotlib and fonttools are installed but never loaded live.

## Step 2: the fix

The fix is option **a**: the same package and version, as the CPU build. `torch==2.14.1+cpu` and
`torchvision==0.29.1+cpu` come from PyTorch's CPU index (`https://download.pytorch.org/whl/cpu`).
The laptop already runs this build (`bridge/requirements.txt`: `torch==2.14.1+cpu`).

| File | Change |
|---|---|
| `requirements-pi.txt` | `torch==2.14.1+cpu`, `torchvision==0.29.1+cpu`, with an explanation |
| `setup.sh` | adds the CPU index on aarch64 too, not only x86_64, in the internet and system-Python routes (that fallback would otherwise pull PyPI's CUDA torch plus ~3 GB of NVIDIA wheels) |
| `requirements-pi-compat.txt` | comment: the `+cpu` builds sort above PyPI's same-numbered CUDA builds, and setup.sh refuses a CUDA build |
| `bridge/scripts/fetch_offline.py` | downloads from the CPU index too, and removes cached wheels that are no longer pinned |
| wheelhouse | torch 454 MB to 159 MB, torchvision 7.6 MB to 2.1 MB (sha256 checked against the index) |

**Final wheelhouse scan** (`pendrive/SmartTraffic/offline`): **433 ELF files, 162 on the live
path, 0 not 16 KB aligned, 0 unresolved on the live path, torch CPU build. Exit 0.**
Every file in every source has a minimum p_align of 0x10000:

| Source | ELF files | On the live path |
|---|---|---|
| torch-2.14.1+cpu | 146 | 12 |
| scipy-1.17.1 | 112 | 86 |
| scikit_learn-1.9.1 | 70 | 0 |
| pillow-12.3.0 | 26 | 14 |
| numpy-2.4.6 | 21 | 14 |
| opencv_python_headless-5.0.0.93 | 15 | 15 |
| python-3.11-aarch64.tar.gz | 10 | 5 |
| torchvision-0.29.1+cpu | 8 | 8 |
| matplotlib-3.11.2 | 8 | 0 |
| fonttools-4.67.0 | 6 | 0 |
| charset_normalizer, lap, psutil, pydantic_core, pyyaml, websockets, uv | 1 or 2 each | all |
| contourpy, kiwisolver, markupsafe | 1 each | 0 |

**Culprits left on the live path: none.**

**Decision equality:** I ran a 120 s PPO replay with the Pi preset (`bridge/out/fix_pi5_check`)
and compared it with the recorded run `ppo_20261018_204045` using `compare_decisions.py`.
Result: **SAME, 4 of 4** (t = 0, 30, 60 and 90 s, same proposed and applied phases, no governor
overrides). The laptop's torch did not change, because it was already `+cpu`. The check confirms
the package; it can't show how aarch64 rounds numbers (see below).

## Step 3: setup.sh, start.sh, doctor.sh, make_pendrive.ps1

- **Real error shown.** When the load check fails, a probe imports one module at a time. It
  prints `module that failed: X` and `its error: <last line>`. If Python crashed with no message,
  it prints `Python stopped with no error message (signal SEGV) while importing: X`, using
  `-X faulthandler`. It never prints an empty `|` line, and the full text goes to `setup.log`.
- **classify_failure** (`tools/common.sh`) returns one of: `cuda`, `pagesize` (loader text such as
  "ELF load command ... not page-aligned" or `<jemalloc>: Unsupported system page size`),
  `missing_lib`, `python`, `pagesize_maybe` (a crash with no message on pages above 4 KB),
  `crash` or `unknown`. CUDA and missing-library errors are checked first, so they **can never
  produce the page-size message**. The self-test uses the server's real exit code.
- **CUDA explained.** The import check refuses a CUDA build of torch, so an old CUDA environment
  gets rebuilt. If the libcudart message shows up anyway, setup.sh and start.sh say plainly that
  it is not a page-size problem and how to fix it.
- **4 KB kernel only as the last resort.** setup.sh offers it only when the page size is above
  4 KB AND the failure is `pagesize` or `pagesize_maybe`. It first runs the scan on the
  environment, explains the problem in plain English, and asks
  `Switch this Pi to the 4 KB kernel now? (y/N)`.
  - **Yes:** it checks that `/boot/firmware/kernel8.img` exists, backs up `config.txt`
    (`config.txt.smarttraffic-backup-<date>`), and appends `[all]` + `kernel=kernel8.img` only
    if the line isn't already there. Then it says to reboot and run `bash setup.sh` again.
  - **No**, or when not run from a terminal: it prints the manual steps and how to undo them.
  - If the line is already there but the page size is still 16 KB, it says to reboot. The boot
    config is never changed without a "y".
- **doctor.sh** shows whether `kernel=kernel8.img` is set (and whether a reboot is pending), the
  torch build (CPU or CUDA), and the `check_pagesize.py` result for `.venv`.
- **make_pendrive.ps1** runs the scanner on `offline/`. The build **fails** if a live-path library
  needs a library that isn't there, or if torch is a CUDA build. A live-path library that isn't
  16 KB aligned also fails the build unless `-AllowPageSizeRisk` is given (that waives only the
  alignment check). The result appears in the build summary.

## Step 4: tests

| Test | Result |
|---|---|
| Rebuild (`make_pendrive.ps1`) | Built, Pi 5 check **OK**. Package **956.8 MB** (242 files), was 1,243 MB; `offline/` 360 MB, was 646 MB; without `offline/`: 596.8 MB |
| Final wheelhouse scan | 433 ELF files, 0 problems (table above) |
| Scanner on the old CUDA wheelhouse | exit 2: 22 unresolved on the live path, "torch 2.14.1+cu130 is a CUDA 13.0 build" |
| Scanner on a uv copy patched to `p_align 0x1000` | exit 1: flagged as live and not 16 KB aligned (shows the alignment check works) |
| `classify_failure`, 14 cases (a reconstruction of the Pi's CUDA traceback, at exit 1 and 139, with 16 KB pages, silent SEGV at 16 KB and 4 KB, missing libgomp, GLIBCXX, loader page-alignment text, jemalloc, ModuleNotFoundError, ...) | 14 of 14. The CUDA text never counts as page size |
| `offer_4k_kernel` on a fake `/boot/firmware` | no kernel8.img: nothing changed; N: nothing changed, manual steps; y: backup made, `[all]` + `kernel=kernel8.img` appended after a trailing `[cm5]` section; run again: "already set, reboot", line not added twice |
| Import probe | missing module: name + error; crash: "signal SEGV while importing: scipy" + faulthandler line; silent crash: "(before the first module)"; laptop venv passes, as does the new CUDA-refusing import check (`torch 2.14.1+cpu`) |
| `start.ps1` from `pendrive/SmartTraffic`, 127.0.0.1 | Ran **about 6.5 minutes** (planned 2; my polling script hung, the server did not). A decision every ~30 s (13 decisions, clip time 0 to 361 s), state `running`, **0 errors**, UI 200 (after its redirect to `/Smart-Traffic-UI/`). `stop.ps1`: port 8000 free, pid file removed |
| `bash -n` on every `.sh` (repo and package) | all OK |
| LF endings on every `.sh`, `tools/common.sh`, `requirements*.txt` | all LF, all ASCII |

The package was rebuilt again after the run, so it ships without that run's logs.

## Should the Pi 5 now work WITHOUT the kernel change?

**Yes, that's the expected result.** The failure was the CUDA torch, which is now replaced by the
CPU build. Every ELF file on the pendrive, the live path and everything else alike, is 64 KB
aligned and loads on a 16 KB-page kernel. Every library the live server loads is present. There
is no jemalloc or other allocator with a fixed page size.

A static scan can't prove that no library assumes 4 KB pages at runtime, so a run on the Pi is
the final proof. If such a crash happens, setup.sh now names the module and offers the 4 KB
kernel, only then and only after asking.

## Still open

- Running the aarch64 binaries. Nothing aarch64 could run here; you are doing the simulation as a
  separate task.
- Decisions on aarch64. The CPU build uses Arm-specific math (OpenBLAS, Arm Compute Library), so
  rounding can differ from the x86 laptop, exactly as before. To check on the Pi, run
  `bridge/runner/run_replay.py --mode ppo --max-seconds 120 --preset pi` followed by
  `compare_decisions.py`.
- The internet route now also needs `download.pytorch.org` (the offline route needs nothing).
