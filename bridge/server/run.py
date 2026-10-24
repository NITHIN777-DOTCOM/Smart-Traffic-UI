"""Start the live backend: the 3 clips through engine/'s model in real time + the web API.

    .venv/Scripts/python server/run.py [--port 8000] [--host 127.0.0.1] [--mode ppo] [--scenario S]

(bridge/run_live.ps1 / run_live.sh do this, after building the UI if needed.)
Loads every controller (PPO, LQF, round robin) once, so the UI can switch between them while
it runs. Seeds and torch threads as in run_replay.py; CPU only. The full live trace goes to
bridge/out/live_<timestamp>/trace.jsonl. Open http://<host>:<port>/ for the UI.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE))
from bridge_common import BRIDGE_DIR, load_config, verify_engine  # noqa: E402
import ppo_env  # noqa: E402


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--mode", choices=("ppo", "lqf", "round_robin"), default="ppo", help="mode at start-up")
    ap.add_argument("--scenario", default=None, help="deployment-manifest entry (default: its default_scenario)")
    ap.add_argument("--preset", choices=("default", "pi"), default="default",
                    help="performance settings: default, or pi (lighter; start.sh picks it on ARM)")
    ap.add_argument("--clip-s", type=float, default=None,
                    help="testing only: loop the clips after this many seconds instead of the full clip")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config()
    app_dir = ppo_env.prepare(cfg)      # may re-exec with PYTHONDONTWRITEBYTECODE=1
    engine_info = verify_engine(cfg)
    from pipeline import apply_preset
    preset_changes = apply_preset(cfg, args.preset)
    print(f"[live] preset {args.preset}: {preset_changes or 'bridge.yaml as is'}")
    if args.clip_s:
        cfg["video"]["duration_s"] = float(args.clip_s)
        print(f"[live] TESTING: clips loop every {args.clip_s:g} s")
    print(f"[live] engine/ verified: {engine_info['files']} files from PPO commit {engine_info['commit'][:12]}")

    import uvicorn

    from pipeline import MODES, Pipeline, seed_everything
    from server.app import create_app
    from server.live import LiveEngine

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = (BRIDGE_DIR / "out" / f"live_{stamp}").resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    seeds = seed_everything(cfg)
    (run_dir / "live_manifest.json").write_text(json.dumps({
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "engine": engine_info, "seeds": seeds, "start_mode": args.mode, "scenario": args.scenario,
        "pacing": "real time; frames dropped when perception falls behind",
        "decision_interval_s": cfg["decision_interval_s"], "lqf_interval_s": cfg["lqf_interval_s"],
    }, indent=2), encoding="utf-8")

    def make_pipeline():
        cwd = os.getcwd()
        try:
            os.chdir(run_dir)  # anything a library drops in the CWD lands in the run folder
            return Pipeline(cfg, app_dir, run_dir, args.mode, scenario=args.scenario,
                            controllers=MODES, rr_source="cycle", live=True)
        finally:
            os.chdir(cwd)

    engine = LiveEngine(make_pipeline, cfg, out_dir=run_dir, start_mode=args.mode)
    print(f"[live] trace -> {run_dir}; UI at http://{args.host}:{args.port}/", flush=True)
    browser_videos = os.environ.get("SMART_TRAFFIC_BROWSER_VIDEO_DIR")
    app = create_app(engine, videos=Path(browser_videos)) if browser_videos else create_app(engine)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
