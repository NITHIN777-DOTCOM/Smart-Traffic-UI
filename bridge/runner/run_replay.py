"""Replay the Chennai T-junction clips through the PPO repo's perception + policy.

    .venv/Scripts/python runner/run_replay.py --mode ppo [--scenario S | --checkpoint PATH] [--max-seconds 60]
    .venv/Scripts/python runner/run_replay.py --mode round_robin [--max-seconds 60]

The PPO model comes from the PPO repo's deployment manifest (configs/deployed_models.json,
its default_scenario entry; --scenario picks another). The checkpoint's stored
intersection_config and device, and the manifest's decision_cadence, are deliberately
overridden; every override is listed in manifest.json under "overrides".

Imports (read-only, via sys.path) the PPO repo's PerceptionObservationAdapter (video
replay + CameraBridge + StateExtractor), the PPO checkpoint/policy, EdgeCaseGovernor,
phase_topology and SignalProgram, and drives them on a FIXED decision cadence of
`decision_interval_s` clip seconds:

  * ppo: at each decision the policy (legal mask on, governor on, untrained inputs
    neutralised) picks a phase. Same phase -> green continues, no yellow. Different
    phase -> 3 s yellow, 2 s all-red, then the new green. The model's duration output is
    logged but never used for timing.
  * round_robin: the signal follows bridge/data/assumed_signals.csv ("Assumed signal
    timing (no signal visible in footage)"). Perception still runs so counts exist.

Recorded footage is OPEN LOOP: actions do not change the frames. Outputs go to
bridge/out/<mode>_<timestamp>/ (trace.jsonl + manifest.json). The PPO code runs from
engine/ (a copy checked against engine/ENGINE_SOURCE.md); Santhosh's repo is not used.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bridge_common import (ARMS, ASSUMED_LABEL, BRIDGE_DIR, CONFIG_PATH, bridge_git, file_sha256,  # noqa: E402
                           load_config, ui_path, verify_engine)
import ppo_env  # noqa: E402

# Packages whose exact versions go into manifest.json (and from there into run_info.json).
VERSION_PACKAGES = ("torch", "ultralytics", "opencv-python", "numpy", "lap", "scipy", "PyYAML")


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=("ppo", "lqf", "round_robin"), required=True)
    ap.add_argument("--scenario", default=None,
                    help="deployment-manifest entry to use (default: its default_scenario)")
    ap.add_argument("--checkpoint", default=None,
                    help="PPO checkpoint (.pth) instead of the manifest entry (the entry is still recorded)")
    ap.add_argument("--max-seconds", type=float, default=None, help="stop after this much clip time")
    ap.add_argument("--out", default=None, help="run folder (default bridge/out/<mode>_<timestamp>)")
    ap.add_argument("--label", default="", help="free-text note stored in the manifest")
    ap.add_argument("--preset", choices=("default", "pi"), default="default", help="performance preset (pipeline.PRESETS)")
    ap.add_argument("--perception-stride", type=int, default=None, help="override: frames per observation")
    ap.add_argument("--detector-imgsz", type=int, default=None, help="override: YOLO input size (default 640)")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config()
    app = ppo_env.prepare(cfg)
    from pipeline import apply_preset
    preset_changes = apply_preset(cfg, args.preset, {"perception_stride": args.perception_stride,
                                                     "detector_imgsz": args.detector_imgsz})
    if preset_changes:
        print(f"[replay] preset {args.preset}: {preset_changes}")          # may re-exec with PYTHONDONTWRITEBYTECODE=1
    engine = verify_engine(cfg)        # engine/ must match engine/ENGINE_SOURCE.md byte for byte
    head = engine["commit"]
    print(f"[replay] engine/ verified: {engine['files']} files from PPO commit {head[:12]}")
    if cfg.get("ppo_commit") and head != cfg["ppo_commit"]:
        print(f"[replay] WARNING: engine commit {head[:12]} != bridge.yaml ppo_commit {cfg['ppo_commit'][:12]}")
    from pipeline import Pipeline, seed_everything

    seeds = seed_everything(cfg)
    git_at_start = bridge_git()  # the code that actually runs, before anyone can commit mid-run

    import numpy as np

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.out) if args.out else BRIDGE_DIR / "out" / f"{args.mode}_{stamp}"
    run_dir = run_dir.resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    pipe = Pipeline(cfg, app, run_dir, args.mode, scenario=args.scenario, checkpoint=args.checkpoint)
    replay, calib, replay_path = pipe.replay, pipe.calib, pipe.replay_path
    config_files = {
        "bridge/config/bridge.yaml": CONFIG_PATH,
        "bridge/config/replay_tjunction.yaml": BRIDGE_DIR / "config" / "replay_tjunction.yaml",
        "bridge/config/calibration.yaml": BRIDGE_DIR / "config" / "calibration.yaml",
        "bridge/data/assumed_signals.csv": ui_path(cfg["assumed_signals_csv"]),
        "resolved_replay_config.yaml": replay_path,
        f"engine/{cfg.get('ppo_app_subdir', 'smart_traffic_ppo')}/{replay['camera_config']}": app / replay["camera_config"],
    }
    # Hashed now, not at the end: a file edited mid-run must not be recorded as the one used.
    config_sha256 = {k: file_sha256(p) for k, p in config_files.items()}
    os.chdir(run_dir)  # anything a library drops in the CWD lands in our run folder

    interval = pipe.interval
    trace_path = run_dir / "trace.jsonl"
    started_wall = time.time()
    step = 0
    last_t = 0.0
    eof = False

    with pipe.open(), trace_path.open("w", encoding="utf-8", newline="\n") as trace:
        pipe.start_episode("tjunction-" + args.mode)
        print(f"[replay] adapter ready ({time.time() - started_wall:.1f} s); running {args.mode}")
        while True:
            t0 = time.perf_counter()
            packets = pipe.adapter.read_frame_packets()
            if any(p is None for p in packets.values()):
                eof = True
                break
            clock = float(np.mean([p.timestamp_s for p in packets.values()]))
            if args.max_seconds is not None and clock >= args.max_seconds - 1e-9:
                break
            row = pipe.step(packets, t0)
            if row is None:
                eof = True
                break
            trace.write(json.dumps(row) + "\n")
            step += 1
            last_t = clock
            if step % 180 == 0:
                trace.flush()
                rate = step / max(1e-6, time.time() - started_wall)
                print(f"[replay] t={clock:7.1f}s steps={step} decisions={pipe.decisions} "
                      f"{rate:.2f} steps/s greens={row['green_arms']}", flush=True)

    decisions, overrides, failures = pipe.decisions, pipe.overrides, pipe.failures
    latencies, unique_tracks, governor = pipe.latencies, pipe.unique_tracks, pipe.governor
    ckpt_info, selected, config_overrides = pipe.ckpt_info, pipe.selected, pipe.config_overrides
    untrained, topology, initial_green = pipe.untrained, pipe.topology, pipe.initial_green
    wall_s = time.time() - started_wall
    lat = np.asarray(latencies[1:] or latencies, dtype=float)
    media_report = {}
    report_path = ui_path(cfg["normalised_videos_dir"]) / "media_report.json"
    if report_path.is_file():
        media_report = json.loads(report_path.read_text(encoding="utf-8"))
    import importlib.metadata as md
    import reward_label
    versions = {}
    for name in VERSION_PACKAGES:
        try:
            versions[name] = md.version(name)
        except md.PackageNotFoundError:
            versions[name] = None
    manifest = {
        "mode": args.mode,
        "label": args.label,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "open_loop": True,
        "claim_boundary": "video_replay_open_loop: recorded frames do not respond to signal "
                          "decisions; no causal traffic-control metric",
        "checkpoint": ({"path": ckpt_info["path"], "file": Path(ckpt_info["path"]).name,
                        "sha256": ckpt_info["sha256"],
                        "reward_label": ckpt_info["label"],
                        "reward_file": ckpt_info["reward_file"],
                        "reward_mismatches": ckpt_info["mismatches"],
                        "stored_reward": ckpt_info["stored"],
                        "episode": ckpt_info["episode"],
                        "provisional": not reward_label.is_aligned(ckpt_info["label"])} if ckpt_info else None),
        "deployed_model": ({"manifest": selected["manifest_rel"], "manifest_sha256": selected["manifest_sha256"],
                            "manifest_updated": selected["manifest_updated"],
                            "default_scenario": selected["default_scenario"],
                            "scenario": selected["scenario"], "scenario_source": selected["scenario_source"],
                            "entry": selected["entry"], "runner_contract": selected["runner_contract"],
                            "checkpoint_from_manifest": not args.checkpoint} if selected else None),
        "overrides": config_overrides,
        "reproducibility": {**seeds, "bridge_git": git_at_start,
                            "config_sha256": config_sha256,
                            "platform": platform.platform()},
        # The code that ran: engine/ (a verified copy of the PPO repo at `commit`).
        "ppo_repo": {"path": str(ppo_env.ppo_app(cfg)), "commit": head, "pinned_commit": cfg.get("ppo_commit"),
                     "code_source": "engine", "engine_files_verified": engine["files"]},
        "controller": ({"governor": cfg.get("governor"), "legal_mask": cfg.get("legal_mask"),
                        "untrained_inputs": cfg.get("untrained_inputs"),
                        "untrained_inputs_neutralised": int(untrained.sum()) if untrained is not None else 0,
                        "duration_output": "logged only, not used for timing"}
                       if args.mode == "ppo" else
                       {"type": "longest_queue_first", "governor": "not used", "ppo": "not used",
                        "rule": "bridge/lqf.py (arm with the longest StateExtractor queue gets green; "
                                "ties: current green, then West, East, South)",
                        "queue_input": "ApproachState.queue_length (normalised, uncalibrated)",
                        "interval_s": interval}
                       if args.mode == "lqf" else
                       {"type": "assumed_round_robin", "source": cfg["assumed_signals_csv"],
                        "label": ASSUMED_LABEL}),
        "cadence": {"decision_interval_s": interval, "yellow_s": cfg["yellow_s"], "all_red_s": cfg["all_red_s"],
                    "same_phase": "extend green, no yellow",
                    "different_phase": "yellow then all-red then new green"},
        "initial_signal": {"source": ASSUMED_LABEL, "green_at_t0": initial_green},
        "topology": topology,
        "calibration_status": calib.get("status", "uncalibrated"),
        "config": {"bridge": cfg, "replay": replay, "calibration": calib},
        "clip": {"processed_until_s": last_t, "reached_eof": eof,
                 "max_seconds": args.max_seconds, "media": media_report},
        "steps": step,
        "decisions": decisions,
        "governor_overrides": overrides,
        "unique_tracks": {a: len(unique_tracks[a]) for a in ARMS},
        "governor_rule_counts": governor.get_rule_counts() if governor is not None else None,
        "failures": failures,
        "latency_ms": {"mean": float(lat.mean()), "p50": float(np.percentile(lat, 50)),
                       "p95": float(np.percentile(lat, 95)), "max": float(lat.max())} if lat.size else None,
        "wall_time_s": round(wall_s, 1),
        "python": platform.python_version(),
        "versions": versions,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    print(f"[replay] done: {step} steps, {decisions} decisions, {overrides} overrides, "
          f"{last_t:.1f} s of clip in {wall_s:.0f} s wall -> {run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
