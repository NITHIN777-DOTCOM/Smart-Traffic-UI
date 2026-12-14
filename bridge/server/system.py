"""GET /api/system: proof that the model is running on this device (the dashboard's Live proof panel).

Device facts come from the OS (works on Raspberry Pi OS and Ubuntu: temperature is read from
/sys/class/thermal, not vcgencmd). The log is built from the live engine's recent rows.
"""
from __future__ import annotations

import os
import platform
import socket
import sys
from pathlib import Path

try:
    import psutil
except ImportError:  # psutil is pinned in requirements; keep the endpoint alive without it
    psutil = None

ARM_SHORT = {"West": "W", "East": "E", "South": "S"}
_proc = psutil.Process() if psutil else None
if psutil:
    psutil.cpu_percent(None)          # prime the counters so the first reading is real
    _proc.cpu_percent(None)


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").replace("\x00", "").strip() or None
    except OSError:
        return None


def _os_name() -> str:
    text = _read("/etc/os-release") or ""
    for line in text.splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return f"{platform.system()} {platform.release()}"


def _temp_c() -> float | None:
    raw = _read("/sys/class/thermal/thermal_zone0/temp")
    if raw and raw.lstrip("-").isdigit():
        return round(int(raw) / 1000.0, 1)
    if psutil and hasattr(psutil, "sensors_temperatures"):
        try:
            for entries in psutil.sensors_temperatures().values():
                if entries:
                    return round(float(entries[0].current), 1)
        except Exception:
            pass
    return None


def _lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))   # no packet is sent
            return s.getsockname()[0]
    except OSError:
        return None


_DEVICE = {
    "model": _read("/proc/device-tree/model") or platform.node() or "This computer",
    "os": _os_name(),
    "arch": platform.machine(),
    "hostname": platform.node(),
    "cores": os.cpu_count() or 0,
}


def _log(rows: list[dict], limit: int = 120) -> list[dict]:
    """Recent rows as plain log lines: a perception line about once a second, every decision."""
    out: list[dict] = []
    last_t = None
    for row in rows:
        t = float(row["t_s"])
        d = row.get("decision")
        if d:
            arms = d.get("phase_green_arms") or d.get("green_arms") or []
            ctl = {"ppo": "PPO", "lqf": "LQF", "round_robin": "Round robin"}.get(d.get("controller", ""), "Model")
            dur = d.get("requested_duration_s")
            act = "switch" if d.get("switch") else "extend"
            out.append({"t": t, "kind": "decision",
                        "text": f"{ctl} → {' + '.join(arms) or '—'} green"
                                + (f" for {dur} s" if dur else "") + f" ({act})"})
            if d.get("override"):
                rule = (d.get("override_rule") or "").replace("_", " ")
                out.append({"t": t, "kind": "override", "text": f"safety governor: override{f' ({rule})' if rule else ''}"})
            if d.get("error"):
                out.append({"t": t, "kind": "override", "text": f"error: {d['error']}"})
        if last_t is None or t - last_t >= 1.0:
            det = (row.get("vehicles") or {}).get("detections") or {}
            parts = " · ".join(f"{ARM_SHORT.get(a, a)} {int(n)}" for a, n in det.items() if a in ARM_SHORT)
            ms = row.get("latency_ms")
            out.append({"t": t, "kind": "perception",
                        "text": f"vehicles  {parts}" + (f" · {ms:.0f} ms" if isinstance(ms, (int, float)) else "")})
            last_t = t
    return out[-limit:]


def system_info(engine) -> dict:
    live = engine.live()
    with engine.lock:
        rows = list(engine.rows[-240:])
        lat = [round(float(x), 1) for x in engine.latencies[-40:]]
    torch = sys.modules.get("torch")
    mem = None
    if psutil:
        vm = psutil.virtual_memory()
        mem = {"usedMb": round((vm.total - vm.available) / 2**20), "totalMb": round(vm.total / 2**20)}
    return {
        "device": {**_DEVICE, "ip": _lan_ip()},
        "cpu": {"percent": psutil.cpu_percent(None) if psutil else None,
                "processPercent": _proc.cpu_percent(None) if _proc else None},
        "tempC": _temp_c(),
        "mem": mem,
        "torch": {"version": getattr(torch, "__version__", None),
                  "threads": torch.get_num_threads() if torch else None},
        "live": {k: live.get(k) for k in ("state", "mode", "decisions", "steps", "perceptionHz",
                                          "latencyMs", "sessionS", "paused")},
        "latencies": lat,
        "log": _log(rows),
    }


def run_info(engine) -> dict:
    """GET /api/info: what the live UI needs to describe the run, from the running engine's own
    configuration (no saved results). Shaped like RunInfo + RoundRobinCycle in src/data/types.ts."""
    cfg = engine.cfg
    mi = engine.model_info or {}
    di = float(cfg["decision_interval_s"])
    y, ar = float(cfg["yellow_s"]), float(cfg["all_red_s"])
    arms = [a.lower() for a in cfg["source_videos"]]
    provisional = bool(mi.get("provisional", False))
    with engine.lock:
        modes = dict(engine.available)
    return {
        "runInfo": {
            "generatedAt": engine.started_at, "node": None, "modes": modes,
            "modelFile": mi.get("modelFile", ""), "modelDisplay": mi.get("modelFile", ""), "modelSha256": "",
            "rewardLabel": mi.get("rewardLabel") or "ALIGNED", "rewardFile": None,
            "provisional": provisional,
            "provisionalLabel": "Provisional: old-reward model" if provisional else None,
            "deployment": None, "ppoCommit": "", "bridgeCommit": None, "bridgeDirtyAtRun": None,
            "converterSha256": "", "configSha256": None,
            "seeds": {"seed": cfg.get("seed"), "seeded": None, "torchThreads": cfg.get("torch_threads"),
                      "policyAction": None},
            "overrides": [], "cadenceNote": None,
            "cameras": {"inputs": 4, "cameras": arms, "emptyInputs": ["north"], "label": f"{len(arms)} cameras"},
            "packageVersions": {}, "calibration": "uncalibrated", "signalTimingLabel": "Fixed cycle",
            "decisionIntervalS": di, "lqfIntervalS": float(cfg["lqf_interval_s"]), "clipS": float(engine.clip_s),
            "runs": {"ppo": "live", "roundRobin": "live", "lqf": "live"},
            "processedS": {"ppo": 0, "roundRobin": 0, "lqf": 0}, "lqfBridgeCommit": None,
            "governor": cfg.get("governor", "enabled"), "legalMask": cfg.get("legal_mask", "enabled"),
            "untrainedInputs": cfg.get("untrained_inputs", "neutralize"),
            "deviceStatus": "live", "failsafe": "n/a (no signal hardware)",
        },
        "cycle": {"order": ["west", "east", "south"], "greenS": di - y - ar, "yellowS": y, "allRedS": ar,
                  "cycleS": 3 * di, "label": "Fixed cycle", "source": "live engine"},
    }
