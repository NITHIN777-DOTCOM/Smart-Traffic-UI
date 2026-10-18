"""Swap in a new PPO model and regenerate the UI data.

    .venv/Scripts/python scripts/swap_model.py                       # deployment manifest default
    .venv/Scripts/python scripts/swap_model.py --scenario normal     # another manifest entry
    .venv/Scripts/python scripts/swap_model.py --checkpoint C:\\path\\to\\file.pth   # a file sent by hand

1. picks the checkpoint: by default the PPO repo's deployment manifest
   (smart_traffic_ppo/configs/deployed_models.json, default_scenario unless --scenario),
   loaded in place from the PPO repo (read-only). --checkpoint copies a hand-delivered
   file into bridge/models/ instead (never touches the PPO repo);
2. reads its stored reward_config and labels it ALIGNED, ALIGNED (high-demand) or OLD
   (loud warning if OLD);
3. re-runs the PPO replay on the full clip with that checkpoint;
4. re-runs convert.py (uses the newest round-robin run already in bridge/out/);
5. prints a summary.

Options: --max-seconds N for a quick check (convert then needs --allow-partial, which
this script passes automatically when N is given); --no-run to only pick + label.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
from bridge_common import assert_ppo_clean, assert_ppo_commit, load_config  # noqa: E402
import deployed_model  # noqa: E402
import ppo_env  # noqa: E402
import reward_label  # noqa: E402

BANNER = "!" * 78


def label_in_child(path: Path) -> dict:
    """Load the checkpoint in a child process that has the PPO-safe environment."""
    code = ("import json,sys; sys.path.insert(0, r'%s'); import ppo_env; ppo_env.prepare(); "
            "import reward_label; print(json.dumps(reward_label.label_checkpoint(r'%s')))") % (BRIDGE, path)
    out = subprocess.run([sys.executable, "-c", code], env=ppo_env.child_env(), cwd=str(BRIDGE / "out"),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src_group = ap.add_mutually_exclusive_group()
    src_group.add_argument("--scenario", default=None, help="deployment-manifest entry (default: its default)")
    src_group.add_argument("--checkpoint", type=Path, default=None, help="hand-delivered .pth instead of the manifest")
    ap.add_argument("--max-seconds", type=float, default=None)
    ap.add_argument("--no-run", action="store_true")
    ap.add_argument("--allow-other-commit", action="store_true")
    args = ap.parse_args(argv)
    cfg = load_config()
    assert_ppo_clean(cfg, "swap start")
    assert_ppo_commit(cfg, args.allow_other_commit)

    if args.checkpoint:
        src = args.checkpoint.resolve()
        if not src.is_file():
            raise SystemExit(f"checkpoint not found: {src}")
        dest_dir = BRIDGE / "models"
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / src.name
        if src != dest.resolve():
            shutil.copy2(src, dest)
        print(f"[swap] copied {src} -> {dest}")
    else:
        selected = deployed_model.select(cfg, args.scenario)
        dest = selected["checkpoint_path"]
        print(f"[swap] deployment manifest {selected['manifest_rel']} (sha256 {selected['manifest_sha256'][:16]}...)")
        print(f"[swap] scenario {selected['scenario']} ({selected['scenario_source']}) -> {dest.name}")

    (BRIDGE / "out").mkdir(exist_ok=True)
    info = label_in_child(dest)
    print(f"[swap] reward label: {info['label']}  sha256={info['sha256'][:16]}...")
    if not reward_label.is_aligned(info["label"]):
        print(BANNER)
        print("!! WARNING: this checkpoint's reward_config is NOT an aligned reward.")
        print("!! Every output will be labelled PROVISIONAL (old reward).")
        for key, mm in info["mismatches"].items():
            print(f"!!   {key}: checkpoint={mm['checkpoint']} aligned={mm['aligned']}")
        print(BANNER)
    if args.no_run:
        return 0

    from datetime import datetime
    run_dir = BRIDGE / "out" / f"ppo_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    run_cmd = [sys.executable, str(BRIDGE / "runner" / "run_replay.py"), "--mode", "ppo",
               "--label", f"swap_model {dest.name}", "--out", str(run_dir)]
    run_cmd += ["--checkpoint", str(dest)] if args.checkpoint else (["--scenario", args.scenario] if args.scenario else [])
    if args.max_seconds:
        run_cmd += ["--max-seconds", str(args.max_seconds)]
    if args.allow_other_commit:
        run_cmd.append("--allow-other-commit")
    print("[swap] running:", " ".join(run_cmd))
    subprocess.run(run_cmd, check=True, env=ppo_env.child_env())
    # Convert exactly this run (the newest round-robin run is reused).
    conv_cmd = [sys.executable, str(BRIDGE / "convert.py"), "--ppo-run", str(run_dir)]
    if args.max_seconds:
        conv_cmd.append("--allow-partial")
    subprocess.run(conv_cmd, check=True)
    assert_ppo_clean(cfg, "swap end")

    ui_data = BRIDGE.parent / cfg["ui_data_dir"]
    run_info = json.loads((ui_data / "run_info.json").read_text(encoding="utf-8"))
    obs = json.loads((ui_data / "observed_metrics.json").read_text(encoding="utf-8"))["ppo"]
    print("\n=== swap_model summary ===")
    print(f"model           : {run_info['modelDisplay']}")
    print(f"reward label    : {run_info['rewardLabel']}  provisional={run_info['provisional']}")
    print(f"PPO commit      : {run_info['ppoCommit']}")
    print(f"run             : {run_info['runs']['ppo']}  ({run_info['processedS']['ppo']} s of clip)")
    print(f"decisions       : {obs['decisions']}  switches={obs['switches']}  "
          f"extensions={obs['extensions']}  overrides={obs['governorOverrides']}")
    print(f"phases governed : {obs['governedPhases']}")
    print(f"duration asks   : {obs['durationRequestsS']}")
    print(f"UI data         : {ui_data}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
