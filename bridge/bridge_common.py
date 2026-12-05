"""Shared helpers for the bridge: config loading, paths, assumed signal timing.

Kept free of PPO-repo imports so it can be used by the converter and tests
without torch or the PPO code on the path.
"""
from __future__ import annotations

import csv
import os
import subprocess
from pathlib import Path

import yaml

BRIDGE_DIR = Path(__file__).resolve().parent
UI_ROOT = BRIDGE_DIR.parent
CONFIG_PATH = BRIDGE_DIR / "config" / "bridge.yaml"

# The UI's three real arms. North is a blank placeholder camera for the model.
ARMS = ("West", "East", "South")
APPROACH_ORDER = ("North", "East", "South", "West")

ASSUMED_LABEL = "Assumed signal timing (no signal visible in footage)"


def load_config(path: Path | str = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as stream:
        cfg = yaml.safe_load(stream) or {}
    env = os.environ.get("PPO_REPO")
    if env:
        cfg["ppo_repo"] = env
    # start.sh reads these from smarttraffic.conf; unset means "bridge.yaml as is".
    video_dir = os.environ.get("SMART_TRAFFIC_VIDEO_DIR")
    if video_dir:
        cfg["normalised_videos_dir"] = video_dir
    return cfg


def ui_path(rel: str | Path) -> Path:
    """Resolve a path from bridge.yaml relative to the UI repo root."""
    p = Path(rel)
    return p if p.is_absolute() else (UI_ROOT / p)


def node_data_dir(cfg: dict) -> Path:
    """public/data/nodes/<node_id>/: each junction's UI data lives in its own folder."""
    return ui_path(cfg["ui_data_dir"]) / "nodes" / cfg["node_id"]


def ppo_repo(cfg: dict) -> Path:
    return Path(cfg["ppo_repo"]).resolve()


ENGINE_SOURCE_MD = UI_ROOT / "engine" / "ENGINE_SOURCE.md"


def engine_app(cfg: dict) -> Path:
    """engine/smart_traffic_ppo/: the copied model the bridge runs (scripts/sync_engine.py)."""
    return ui_path(cfg.get("engine_dir", "engine")) / cfg.get("ppo_app_subdir", "smart_traffic_ppo")


def ppo_app(cfg: dict, source: str | None = None) -> Path:
    """The smart_traffic_ppo folder whose code the bridge runs.

    `engine` (bridge.yaml `code_source`, the default) is this repo's copy; `ppo_repo` is
    Santhosh's working tree, used only by sync_engine.py.
    """
    source = source or cfg.get("code_source", "engine")
    if source == "engine":
        return engine_app(cfg)
    return ppo_repo(cfg) / cfg.get("ppo_app_subdir", "smart_traffic_ppo")


def read_engine_source(path: Path = ENGINE_SOURCE_MD) -> dict:
    """Commit and (file, sha256) rows recorded in engine/ENGINE_SOURCE.md."""
    if not path.is_file():
        raise SystemExit(f"BLOCKER: {path} missing (run bridge/scripts/sync_engine.py)")
    commit, files = None, []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("- Commit: `"):
            commit = line.split("`")[1]
        elif line.startswith("| `"):
            cells = [c.strip().strip("`") for c in line.strip("|").split("|")]
            files.append((cells[0], cells[2]))
    if not commit or not files:
        raise SystemExit(f"BLOCKER: {path} has no commit or file table")
    return {"commit": commit, "files": files}


def verify_engine(cfg: dict) -> dict:
    """Every engine/ file must match ENGINE_SOURCE.md; returns {commit, files}."""
    src = read_engine_source()
    app = engine_app(cfg)
    bad = []
    for rel, digest in src["files"]:
        path = app / rel
        if not path.is_file():
            bad.append(f"missing {rel}")
        elif file_sha256(path) != digest:
            bad.append(f"changed {rel}")
    if bad:
        raise SystemExit("BLOCKER: engine/ does not match ENGINE_SOURCE.md:\n  " + "\n  ".join(bad))
    return {"commit": src["commit"], "files": len(src["files"])}


def ppo_git_status(cfg: dict) -> str:
    """Porcelain status of the PPO repo; must always be empty."""
    out = subprocess.run(["git", "-C", str(ppo_repo(cfg)), "status", "--porcelain"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def ppo_head(cfg: dict) -> str:
    out = subprocess.run(["git", "-C", str(ppo_repo(cfg)), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def assert_ppo_clean(cfg: dict, when: str) -> None:
    status = ppo_git_status(cfg)
    if status:
        raise SystemExit(f"BLOCKER: PPO repo git status not empty ({when}):\n{status}")
    print(f"[bridge] PPO repo git status clean ({when})")


def assert_ppo_commit(cfg: dict, allow_other: bool = False) -> str:
    """HEAD of the PPO repo; must be the commit pinned in bridge.yaml."""
    head = ppo_head(cfg)
    pinned = str(cfg.get("ppo_commit") or "")
    if pinned and head != pinned:
        msg = (f"PPO repo HEAD {head[:12]} != pinned ppo_commit {pinned[:12]} (bridge/config/bridge.yaml). "
               "Update the pin after checking the new commit, or pass --allow-other-commit.")
        if not allow_other:
            raise SystemExit("BLOCKER: " + msg)
        print("[bridge] WARNING: " + msg)
    return head


def ppo_show(cfg: dict, rel: str, commit: str | None = None) -> str:
    """A PPO-repo file's text at a commit (default: the pinned one), via `git show`.

    `rel` is relative to the PPO repo root. Reading from the object store, not the
    working tree, makes the result depend on the commit only.
    """
    rev = commit or cfg["ppo_commit"]
    out = subprocess.run(["git", "-C", str(ppo_repo(cfg)), "show", f"{rev}:{rel}"],
                         capture_output=True, check=True)
    return out.stdout.decode("utf-8")


def bridge_git() -> dict:
    """Commit of this (UI) repo and whether the bridge folder has uncommitted changes.

    The pendrive package (and a Pi installed from it) has no .git folder and often no git:
    then both are None instead of a crash, and the manifest says why.
    """
    try:
        head = subprocess.run(["git", "-C", str(UI_ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(UI_ROOT), "status", "--porcelain", "--", "bridge"],
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "bridge_dirty": None, "note": "not a git checkout (e.g. the pendrive package)"}
    return {"commit": head, "bridge_dirty": bool(dirty)}


def file_sha256(path: Path | str) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Assumed signal timing (no signal visible in footage)
# West -> East -> South, each 25 s green + 5 s clearance (3 s yellow + 2 s all-red).
# ---------------------------------------------------------------------------
GREEN_S = 25.0
YELLOW_S = 3.0
ALL_RED_S = 2.0
SLOT_S = GREEN_S + YELLOW_S + ALL_RED_S
CYCLE = ("West", "East", "South")
CYCLE_S = SLOT_S * len(CYCLE)


def assumed_aspects(t_s: float) -> dict:
    """Exact assumed aspects at clip time t (one arm non-red at a time)."""
    t = t_s % CYCLE_S
    slot = int(t // SLOT_S)
    within = t - slot * SLOT_S
    aspects = {arm: "red" for arm in ARMS}
    if within < GREEN_S:
        aspects[CYCLE[slot]] = "green"
    elif within < GREEN_S + YELLOW_S:
        aspects[CYCLE[slot]] = "yellow"
    return aspects


def assumed_last_green_end(arm: str, t_s: float) -> float | None:
    """Clip time at which `arm` was last green before t (may be negative)."""
    slot = CYCLE.index(arm)
    k = (t_s - slot * SLOT_S) // CYCLE_S
    start = slot * SLOT_S + k * CYCLE_S
    end = start + GREEN_S
    return min(end, t_s) if start <= t_s else end - CYCLE_S


def read_assumed_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for r in rows:
        r["t_s"] = float(r["t_s"])
    return rows


def csv_aspects(rows: list[dict], t_s: float) -> dict:
    """Aspects from the 5 s CSV. A 'yellow' row covers the 5 s clearance:
    its first 3 s are shown yellow, its last 2 s all-red."""
    row = rows[0]
    for r in rows:
        if r["t_s"] <= t_s + 1e-9:
            row = r
        else:
            break
    out = {}
    for arm in ARMS:
        aspect = row[arm.lower()]
        if aspect == "yellow" and t_s - row["t_s"] >= YELLOW_S:
            aspect = "red"
        out[arm] = aspect
    return out
