"""Copy the live pipeline's files from the PPO repo into engine/ (read-only on the PPO side).

    .venv/Scripts/python scripts/sync_engine.py            # copy + rewrite engine/ENGINE_SOURCE.md
    .venv/Scripts/python scripts/sync_engine.py --check    # only verify engine/ against ENGINE_SOURCE.md

FILES is the exact set run_replay.py opens or imports from smart_traffic_ppo/ in all three
modes (traced with a Python audit hook on 2026-10-22, PPO commit dfd7c5e). Every file is
copied byte for byte; nothing in engine/ is edited by hand. Refuses to run when the PPO repo
has uncommitted changes, so ENGINE_SOURCE.md always names a commit that holds these bytes.
Files that leave FILES are deleted from engine/; nothing else there is touched.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_common import (ENGINE_SOURCE_MD, engine_app, file_sha256, load_config, ppo_app,  # noqa: E402
                           ppo_git_status, ppo_repo, read_engine_source, verify_engine)

FILES = (
    # weights: deployed PPO checkpoint (manifest default_scenario rush_hour), YOLO26n, lane model
    "models/ppo_rush_hour_mlp_aligned_rand_101_final.pth",
    "models/yolo26n.pt",
    "lane_weight.pt",
    # configs
    "configs/camera_yolo26.yaml",
    "configs/deployed_models.json",
    # code
    "src/__init__.py",
    "src/baselines/__init__.py",
    "src/baselines/adaptive_simple.py",
    "src/baselines/base.py",
    "src/baselines/demand.py",
    "src/baselines/fixed_time.py",
    "src/baselines/fully_actuated.py",
    "src/baselines/longest_queue.py",
    "src/baselines/pressure_proxy.py",
    "src/baselines/random_controller.py",
    "src/cmnn/__init__.py",
    "src/cmnn/features.py",
    "src/deployment/__init__.py",
    "src/deployment/signal_program.py",
    "src/deployment/video_replay.py",
    "src/perception/__init__.py",
    "src/perception/camera_bridge.py",
    "src/perception/kinematics.py",
    "src/perception/lane_detector.py",
    "src/perception/lane_direction.py",
    "src/perception/state_extractor.py",
    "src/perception/tracker.py",
    "src/perception/vehicle_classes.py",
    "src/perception/vehicle_table.py",
    "src/ppo/__init__.py",
    "src/ppo/agent.py",
    "src/ppo/checkpoint.py",
    "src/ppo/history.py",
    "src/ppo/memory.py",
    "src/ppo/networks.py",
    "src/ppo/normalization.py",
    "src/safety/__init__.py",
    "src/safety/edge_case_governor.py",
    "src/state/__init__.py",
    "src/state/historical.py",
    "src/state/phase_topology.py",
    "src/state/temporal.py",
    "src/state/traffic_state.py",
    "src/state/weather.py",
    "src/sumo_env/__init__.py",
    "src/sumo_env/sumo_generator.py",
    "src/utils/__init__.py",
    "src/utils/paths.py",
)

NOT_COPIED = ("legacy/, logs/, results/, research/, sumo_files/, data/, notebooks, docs, "
              "training-only code, every other checkpoint. Lazy imports never reached by the "
              "replay (CMNN inference: use_cmnn is off; intersection_runner.crop_road_frame: no "
              "road has crop_roi) are not copied either.")


def git(cfg: dict, *args: str) -> str:
    return subprocess.run(["git", "-C", str(ppo_repo(cfg)), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def write_source_md(cfg: dict, rows: list[tuple[str, int, str]]) -> None:
    commit = git(cfg, "rev-parse", "HEAD")
    branch = git(cfg, "branch", "--show-current") or "(detached)"
    date, subject = git(cfg, "log", "-1", "--format=%ci%n%s", commit).split("\n", 1)
    total = sum(size for _, size, _ in rows)
    lines = [
        "# Engine source",
        "",
        "A byte-for-byte copy of the files the live pipeline needs from Santhosh's PPO repo.",
        "Written by `bridge/scripts/sync_engine.py`; do not edit files in `engine/` by hand.",
        "The bridge checks every file below against its SHA-256 before it runs.",
        "",
        f"- Source repo: `{ppo_repo(cfg)}`",
        f"- App folder: `{cfg.get('ppo_app_subdir', 'smart_traffic_ppo')}`",
        f"- Branch: `{branch}`",
        f"- Commit: `{commit}`",
        f"- Commit date: {date}",
        f"- Commit subject: {subject}",
        f"- Copied: {datetime.now().astimezone().isoformat(timespec='seconds')}",
        f"- Files: {len(rows)}, {total:,} bytes",
        f"- Not copied: {NOT_COPIED}",
        "",
        "| File | Bytes | SHA-256 |",
        "|---|---:|---|",
        *(f"| `{rel}` | {size} | `{digest}` |" for rel, size, digest in rows),
        "",
    ]
    ENGINE_SOURCE_MD.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only verify engine/ against ENGINE_SOURCE.md")
    args = ap.parse_args(argv)
    cfg = load_config()
    if args.check:
        info = verify_engine(cfg)
        print(f"[engine] OK: {info['files']} files match ENGINE_SOURCE.md (commit {info['commit'][:12]})")
        return 0

    status = ppo_git_status(cfg)
    if status:
        raise SystemExit(f"BLOCKER: PPO repo has uncommitted changes; refusing to copy:\n{status}")
    src_root, dst_root = ppo_app(cfg, source="ppo_repo"), engine_app(cfg)
    previous = {rel for rel, _ in read_engine_source()["files"]} if ENGINE_SOURCE_MD.is_file() else set()
    rows = []
    for rel in FILES:
        src = src_root / rel
        if not src.is_file():
            raise SystemExit(f"missing in the PPO repo: {src}")
        dst = dst_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        digest = file_sha256(dst)
        if digest != file_sha256(src):
            raise SystemExit(f"copy mismatch: {rel}")
        rows.append((rel, dst.stat().st_size, digest))
    for rel in sorted(previous - set(FILES)):
        (dst_root / rel).unlink(missing_ok=True)
        print(f"[engine] removed {rel} (no longer in FILES)")
    write_source_md(cfg, rows)
    if ppo_git_status(cfg):
        raise SystemExit("BLOCKER: PPO repo git status changed during the copy")
    info = verify_engine(cfg)
    print(f"[engine] copied {len(rows)} files ({sum(r[1] for r in rows):,} bytes) from commit "
          f"{info['commit'][:12]} -> {dst_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
