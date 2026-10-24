"""The replay pipeline, one frame at a time: perception -> controller -> SignalProgram.

Shared by the offline runner (runner/run_replay.py) and the live server (server/). The
per-step logic is run_replay.py's, moved here unchanged; the live server adds three things
the offline runner never uses:

  * set_mode(): switch controller while running. The running green always clears
    (3 s yellow, 2 s all-red); the new controller decides at once and its green follows.
  * a round-robin controller that drives SignalProgram (`rr_source="cycle"`), so it can
    be switched into and out of with the same interlock. Offline round robin still reads
    bridge/data/assumed_signals.csv directly (`rr_source="csv"`), as before.
  * restart_clip(): the clips loop; the signal keeps running across the restart.

Import only after ppo_env.prepare() (PPO code on sys.path, outputs redirected).
"""
from __future__ import annotations

import os
import random
import time
from pathlib import Path

import numpy as np

from bridge_common import ARMS, ASSUMED_LABEL, BRIDGE_DIR, assumed_last_green_end, csv_aspects, read_assumed_csv, ui_path
import deployed_model
import lqf

PHASE_NAMES = ("NS-through", "NS-protected", "EW-through", "EW-protected")
DURATION_MAP = {0: 15.0, 1: 30.0, 2: 45.0, 3: 60.0}
# Normaliser for the remaining-phase-time input: the repo replay profile's max_green_s
# (sumo_free_env normalises by max_green), not the bridge's open-ended SignalProgram cap.
REMAINING_TIME_SCALE_S = 60.0
# Long enough that a green never ends by itself: the 30 s cadence owns every switch.
HOLD_GREEN_S = 1.0e5
MODES = ("ppo", "lqf", "round_robin")
# Live round robin: West -> East -> South, one arm green at a time (assumed_signals.csv's order).
RR_ORDER = ("West", "East", "South")


def resolve_checkpoint(app: Path, value: str | None, selected: dict) -> Path:
    if not value:
        return selected["checkpoint_path"]
    raw = Path(value)
    if raw.is_absolute():
        return raw
    for base in (Path.cwd(), app, BRIDGE_DIR):
        if (base / raw).is_file():
            return (base / raw).resolve()
    return (app / raw).resolve()


def seed_everything(cfg: dict) -> dict:
    """Seed every RNG the replay could touch and pin torch's thread count."""
    import torch

    seed = int(cfg.get("seed", 0))
    threads = int(cfg.get("torch_threads", 4))
    if os.environ.get("SMART_TRAFFIC_TORCH_THREADS"):   # start.sh: fewer than 4 CPU cores
        threads = int(os.environ["SMART_TRAFFIC_TORCH_THREADS"])
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(threads)
    return {"seed": seed, "seeded": ["python random", "numpy", "torch"], "torch_threads": threads,
            "policy_action": "deterministic (select_action_deterministic: argmax, no sampling)"}


def checkpoint_overrides(ckpt: dict, cfg: dict, replay: dict, selected: dict) -> list[dict]:
    """Every checkpoint / manifest setting the bridge deliberately does not use."""
    out = []
    device = ckpt.get("ppo_config", {}).get("device")
    out.append({"field": "checkpoint ppo_config.device", "stored": device, "used": "cpu",
                "why": "inference on this laptop's CPU; build_agent_from_checkpoint(device='cpu')"})
    bridge_side = {
        "adjacency": replay["adjacency"], "drive_side": replay["drive_side"],
        "roads": [r["id"] for r in replay["roads"]], "camera_config": replay["camera_config"],
        "perception_stride": replay["perception_stride"],
        "decision_cadence": f"fixed {cfg['decision_interval_s']} s",
        "control_period_s": f"fixed {cfg['decision_interval_s']} s decision cadence",
        "untrained_inputs": cfg.get("untrained_inputs"),
        "signal_output": "none (no device connected)",
    }
    for key, stored in (ckpt.get("intersection_config") or {}).items():
        used = bridge_side.get(key, "not used by the bridge")
        if key == "roads":
            stored = [r.get("id") for r in stored]
        same = stored == used
        out.append({"field": f"checkpoint intersection_config.{key}", "stored": stored, "used": used,
                    "why": ("same value" if same else
                            "bridge T-junction replay config (bridge/config/replay_tjunction.yaml) and "
                            "bridge.yaml are used; the checkpoint's stored intersection_config is ignored")})
    contract = selected.get("runner_contract", {})
    if "decision_cadence" in contract:
        out.append({"field": "manifest runner_contract.decision_cadence", "stored": contract["decision_cadence"],
                    "used": f"fixed {cfg['decision_interval_s']} s",
                    "why": "the bridge's fixed decision cadence on recorded footage"})
    return out


def build_replay_config(cfg: dict, run_dir: Path) -> tuple[Path, dict, dict]:
    import yaml

    template = (BRIDGE_DIR / "config" / "replay_tjunction.yaml").read_text(encoding="utf-8")
    videos = ui_path(cfg["normalised_videos_dir"]).resolve()
    lanes = (BRIDGE_DIR / "out" / "lanes").resolve()
    lanes.mkdir(parents=True, exist_ok=True)
    text = template.replace("${VIDEOS}", videos.as_posix()).replace("${LANES}", lanes.as_posix())
    replay = yaml.safe_load(text)
    calib = yaml.safe_load((BRIDGE_DIR / "config" / "calibration.yaml").read_text(encoding="utf-8"))
    replay["capture_start_time"] = calib["capture_start_time"]
    replay["perception_stride"] = int(cfg.get("perception_stride", replay["perception_stride"]))
    replay["signal"]["yellow_s"] = float(cfg["yellow_s"])
    replay["signal"]["all_red_s"] = float(cfg["all_red_s"])
    for road in replay["roads"]:
        arm = calib["arms"][road["approach"]]
        road["direction_mode"] = arm["direction_mode"]
        road["intersection_point"] = arm["intersection_point"]
        road["calibration"] = dict(arm["calibration"])
        if not Path(road["video"]).is_file():
            raise SystemExit(f"normalised clip missing: {road['video']} (run scripts/prepare_media.py)")
    path = run_dir / "resolved_replay_config.yaml"
    path.write_text(yaml.safe_dump(replay, sort_keys=False), encoding="utf-8")
    return path, replay, calib


# Performance presets: overrides of bridge.yaml. "pi" is what start.sh uses on ARM boards; a
# setting is in it only if the decisions on the same 2 minutes of footage match the default
# (PHASE2_REPORT.md). Keys: perception_stride (frames per observation), detector_imgsz (YOLO
# input size for the vehicle detector; unset = Ultralytics' 640).
#
# Checked on the first 120 s (PPO, 4 decisions) against the default run, 2026-10-23: none of
# perception_stride 10, detector_imgsz 480 or detector_imgsz 320 keeps the decisions (2, 0 and 1
# of 4 the same), so "pi" changes nothing in the model. On a Pi the live loop's frame dropping
# absorbs the slower CPU instead, and the package ships lighter browser clips.
PRESETS = {
    "default": {},
    "pi": {},
}


def apply_preset(cfg: dict, preset: str | None, overrides: dict | None = None) -> dict:
    """bridge.yaml with a preset's (and any explicit) overrides applied; returns what changed."""
    changed = dict(PRESETS[preset or "default"])
    changed.update({k: v for k, v in (overrides or {}).items() if v is not None})
    cfg.update(changed)
    return changed


def vehicle_model_factory(imgsz: int | None):
    """The adapter's YOLO, with a fixed input size for every predict/track call when `imgsz` is set."""
    from ultralytics import YOLO

    if not imgsz:
        return YOLO

    class SizedYOLO(YOLO):
        def predict(self, source=None, stream=False, predictor=None, **kwargs):
            kwargs.setdefault("imgsz", imgsz)
            return super().predict(source, stream, predictor, **kwargs)

        def track(self, source=None, stream=False, persist=False, **kwargs):
            kwargs.setdefault("imgsz", imgsz)
            return super().track(source, stream, persist, **kwargs)

    return SizedYOLO


def make_signal(replay: dict):
    """SignalProgram (engine/, unchanged) plus the one interlock the live server needs."""
    from src.deployment.signal_program import SignalProgram, SignalRequest

    class BridgeSignal(SignalProgram):
        def clear_then(self, phase_index: int, duration_s: float, service_mask: np.ndarray) -> None:
            """Mode switch: the running green always goes yellow, then all-red, then this green.

            Also used when the same phase index is asked for with a different arm set (live
            round robin greens one arm of a phase): a plain request() would change the arms
            with no clearance.
            """
            mask = self._validate_request(phase_index, service_mask)
            duration = float(np.clip(float(duration_s), self.min_green, self.max_green))
            if self.mode == self.GREEN:
                self._pending = SignalRequest(int(phase_index), duration, mask)
                self._start_yellow()
            else:
                self.request(phase_index, duration, mask)

        def change(self, phase_index: int, duration_s: float, service_mask: np.ndarray) -> None:
            """request(), except a different arm set on the same phase index clears first."""
            mask = np.asarray(service_mask, dtype=bool)
            if (self.mode == self.GREEN and int(phase_index) == self.active_phase_index
                    and not np.array_equal(mask[phase_index], self._active_service_mask[phase_index])):
                self.clear_then(phase_index, duration_s, mask)
            else:
                self.request(phase_index, duration_s, mask)

    return BridgeSignal(min_green=float(replay["signal"]["min_green_s"]),
                        max_green=float(replay["signal"]["max_green_s"]),
                        yellow_duration=float(replay["signal"]["yellow_s"]),
                        all_red_duration=float(replay["signal"]["all_red_s"]))


class Pipeline:
    """One junction replay: build once, open(), start_episode(), then step() every frame packet.

    `controllers` are the modes to load (the offline runner loads one, the live server all
    three). `rr_source` is "csv" (offline: aspects straight from assumed_signals.csv, no
    SignalProgram) or "cycle" (live: a W -> E -> S cycle through SignalProgram).
    """

    def __init__(self, cfg: dict, app: Path, run_dir: Path, mode: str, *, scenario: str | None = None,
                 checkpoint: str | None = None, controllers: tuple[str, ...] | None = None,
                 rr_source: str = "csv", live: bool = False):
        self.cfg, self.app, self.run_dir = cfg, app, run_dir
        self.mode = mode
        self.controllers = tuple(controllers or (mode,))
        self.rr_source = rr_source
        self.live = live
        self.replay_path, self.replay, self.calib = build_replay_config(cfg, run_dir)
        self._init(scenario, checkpoint)

    def _init(self, scenario: str | None, checkpoint: str | None) -> None:
        """Topology, controllers, signal and counters from self.replay (tests call this directly)."""
        from src.state.phase_topology import legal_phase_mask, phase_component_mask, phase_movements

        cfg, replay = self.cfg, self.replay

        self.adjacency = np.asarray(replay["adjacency"], dtype=np.float32)
        self.drive_side = replay["drive_side"]
        self.masks = legal_phase_mask(self.adjacency, self.drive_side)
        self.service_mask = phase_component_mask(self.adjacency, self.drive_side)
        phase_arms = {}
        for i, name in enumerate(PHASE_NAMES):
            sources = (("North", "South") if i < 2 else ("East", "West"))
            phase_arms[name] = [src for j, src in enumerate(sources) if self.service_mask[i, j]]
        self.phase_arms = phase_arms
        self.topology = {
            "drive_side": self.drive_side,
            "legal_phase_mask": {n: bool(m) for n, m in zip(PHASE_NAMES, self.masks)},
            "phase_green_arms": phase_arms,
            "phase_movements": {k: [list(m) for m in v] for k, v in phase_movements(self.drive_side).items()},
        }
        print(f"[replay] phase -> green arms: {phase_arms}")
        self.arm_phase = {"West": PHASE_NAMES.index("EW-protected"), "East": PHASE_NAMES.index("EW-through"),
                          "South": PHASE_NAMES.index("NS-through")}
        self.assumed_rows = read_assumed_csv(ui_path(cfg["assumed_signals_csv"]))

        # ---- controllers ---------------------------------------------------------------
        self.agent = self.obs_normalizer = self.governor = None
        self.untrained = None
        self.ckpt_info = None
        self.selected = None
        self.config_overrides = []
        if "ppo" in self.controllers:
            self._load_ppo(scenario, checkpoint)

        self.signal = make_signal(replay)
        # Initial state from the assumed timing: at t=0 West has just turned green.
        self.initial = csv_aspects(self.assumed_rows, 0.0)
        self.initial_green = [a for a in ARMS if self.initial[a] == "green"]
        from src.deployment.signal_program import SignalProgram
        self.SignalProgram = SignalProgram
        if self.signal_driven:
            self.signal.request(self.arm_phase[self.initial_green[0]], HOLD_GREEN_S, self.service_mask)
            self.signal.advance(self.signal.all_red_duration)  # pre-roll: the all-red before t=0
            assert self.signal.mode == SignalProgram.GREEN
        self.rr_next = 1  # live round robin: index into RR_ORDER of the next arm (West is green at t=0)

        self.decisions = 0
        self.overrides = 0
        self.failures = []
        self.latencies = []
        self.unique_tracks = {a: set() for a in ARMS}
        self.feedback_pending = False
        self.prev_clock = None
        self.next_decision_t = 0.0
        self.step_index = 0
        self.last_t = 0.0
        self.pending_mode = None   # live: a mode switch to apply at the next step
        self.adapter = None
        self.id_to_arm = {str(r["id"]): r["approach"] for r in replay["roads"]}

    # ---- setup ---------------------------------------------------------------------------
    def _load_ppo(self, scenario, checkpoint) -> None:
        from src.ppo.checkpoint import build_agent_from_checkpoint, load_checkpoint, restore_normalizers
        from src.safety.edge_case_governor import EdgeCaseGovernor
        import reward_label

        cfg = self.cfg
        selected = deployed_model.select(cfg, scenario)
        contract = selected["runner_contract"]
        if contract.get("untrained_inputs") not in (None, cfg.get("untrained_inputs")):
            raise SystemExit(f"untrained_inputs={cfg.get('untrained_inputs')!r} but the manifest's runner_contract "
                             f"requires {contract['untrained_inputs']!r}")
        ckpt_path = resolve_checkpoint(self.app, checkpoint, selected)
        print(f"[replay] deployment manifest {selected['manifest_rel']} sha256={selected['manifest_sha256'][:16]}... "
              f"scenario={selected['scenario']} ({selected['scenario_source']})")
        self.ckpt_info = reward_label.label_checkpoint(ckpt_path)
        print(f"[replay] checkpoint {ckpt_path.name} reward={self.ckpt_info['label']}")
        if not reward_label.is_aligned(self.ckpt_info["label"]):
            print("[replay] WARNING: checkpoint reward is OLD -> every output is PROVISIONAL (old reward)")
        ckpt = load_checkpoint(str(ckpt_path), device="cpu")
        state_dim = int(ckpt["ppo_config"]["state_dim"])
        if state_dim != int(contract.get("state_dim", 131)) or state_dim != 131:
            raise SystemExit(f"checkpoint state_dim={state_dim}; replay schema and runner_contract need 131")
        self.config_overrides = checkpoint_overrides(ckpt, cfg, self.replay, selected)
        for o in self.config_overrides:
            if o["stored"] != o["used"]:
                print(f"[replay] override {o['field']}: stored {o['stored']!r} -> used {o['used']!r}")
        agent = build_agent_from_checkpoint(ckpt, device="cpu")
        agent.policy.eval()
        agent.policy_old.eval()
        self.obs_normalizer, _ = restore_normalizers(ckpt, state_dim, agent.gamma)
        self.obs_normalizer.freeze()
        agent.reset_episode(env_idx=0)
        self.agent = agent
        self.untrained = np.zeros(state_dim, dtype=bool)
        if cfg.get("untrained_inputs") == "neutralize":
            self.untrained = np.asarray(self.obs_normalizer.untrained_inputs(), dtype=bool)
        if cfg.get("governor") == "enabled":
            self.governor = EdgeCaseGovernor()
            self.governor.reset_episode()
        self.selected = selected
        del ckpt

    @property
    def signal_driven(self) -> bool:
        """True when the bridge runs SignalProgram itself (always, live)."""
        return self.mode in ("ppo", "lqf") or self.rr_source == "cycle"

    @property
    def interval(self) -> float:
        # PPO decides every decision_interval_s; LQF re-checks every lqf_interval_s.
        return float(self.cfg["lqf_interval_s"] if self.mode == "lqf" else self.cfg["decision_interval_s"])

    def open(self):
        from src.deployment.video_replay import PerceptionObservationAdapter

        imgsz = self.cfg.get("detector_imgsz")
        if imgsz:
            # Smaller detector input for the vehicle model only; the lane model is loaded as usual.
            import yaml
            from ultralytics import YOLO

            camera = yaml.safe_load((self.app / self.replay["camera_config"]).read_text(encoding="utf-8"))
            lane_model = YOLO(str((self.app / camera["lane_weights_path"]).resolve()))
            self.adapter = PerceptionObservationAdapter(
                str(self.replay_path), vehicle_model_factory=vehicle_model_factory(int(imgsz)), lane_model=lane_model)
        else:
            self.adapter = PerceptionObservationAdapter(str(self.replay_path))
        return self.adapter

    def close(self) -> None:
        if self.adapter is not None:
            self.adapter.close()
            self.adapter = None

    def start_episode(self, episode_id: str) -> None:
        self.adapter.reset(episode_id)
        # Time-since-green inputs from the assumed timing: when each arm was last green
        # before t=0 (StateExtractor keeps this per approach; North never).
        for arm in ARMS:
            if self.initial[arm] != "green":
                self.adapter.extractor._last_green_time[arm] = float(assumed_last_green_end(arm, 0.0))

    def restart_clip(self, episode_id: str, clip_s: float) -> None:
        """Live: rewind the clips to 0. The signal keeps running; time-since-green carries over."""
        last_green = dict(self.adapter.extractor._last_green_time)
        self.adapter.reset(episode_id)
        for arm, t in last_green.items():
            if t is not None:
                self.adapter.extractor._last_green_time[arm] = float(t) - clip_s
        self.prev_clock = None
        self.next_decision_t = max(0.0, self.next_decision_t - clip_s)

    def skip_frames(self, n: int) -> int:
        """Live: drop n source frames on every stream without decoding (catch up with the wall clock)."""
        done = 0
        for _ in range(max(0, int(n))):
            for stream in self.adapter.streams.values():
                if not stream.capture.grab():
                    stream._eof = True
            done += 1
        return done

    def set_mode(self, mode: str) -> None:
        """Live: switch controller at the next step (clearance, then the new controller's green)."""
        if mode not in self.controllers:
            raise ValueError(f"mode {mode!r} not loaded (have {', '.join(self.controllers)})")
        self.pending_mode = mode

    # ---- one frame -----------------------------------------------------------------------
    def aspects_now(self, clock: float) -> dict:
        if self.signal_driven:
            a = self.signal.aspects()
            return {arm: a[arm] for arm in ("North", *ARMS)}
        a = csv_aspects(self.assumed_rows, clock)
        return {"North": "red", **a}

    def step(self, packets: dict, t0: float) -> dict | None:
        """Observe one frame packet set, decide when due, advance the signal. None at EOF."""
        SignalProgram = self.SignalProgram
        signal = self.signal
        clock = float(np.mean([p.timestamp_s for p in packets.values()]))
        if self.signal_driven and self.prev_clock is not None:
            signal.advance(clock - self.prev_clock)
        self.prev_clock = clock

        switching = self.pending_mode is not None
        if switching:
            self.mode = self.pending_mode
            self.pending_mode = None

        aspects = self.aspects_now(clock)
        if self.signal_driven:
            phase_index = signal.active_phase_index if signal.mode == SignalProgram.GREEN else None
        else:
            greens = [a for a in ARMS if aspects[a] == "green"]
            phase_index = self.arm_phase[greens[0]] if greens else None
        green_now = tuple(a for a in ("North", *ARMS) if aspects[a] == "green")
        is_decision = switching or clock >= self.next_decision_t - 1e-6
        remaining = (0.0 if is_decision else max(0.0, self.next_decision_t - clock)) if green_now else 0.0

        result = self.adapter.observe(frame_packets=packets, phase_index=phase_index,
                                      remaining_phase_time=min(1.0, remaining / REMAINING_TIME_SCALE_S),
                                      adjacency=self.adjacency, active_green_approaches=green_now)
        if result["eof"]:
            return None
        state = result["state"]
        diag = result["diagnostics"]

        if self.governor is not None and self.feedback_pending:
            self.governor.update_feedback(state, {
                "phase": PHASE_NAMES[phase_index] if phase_index is not None else None,
                "source_time_s": clock, "mode": "video_replay_open_loop"})
        self.feedback_pending = False

        decision = None
        if is_decision:
            self.decisions += 1
            self.next_decision_t = (clock if switching else self.next_decision_t) + self.interval
            decision = self._decide(result, state, aspects, clock, switching)

        # Per-arm perception summary (inbound = toward the declared junction point).
        vehicles = {a: 0 for a in ARMS}
        detections = {a: 0 for a in ARMS}
        queued = {a: 0 for a in ARMS}
        for cam_id, cam in diag["per_camera"].items():
            arm = self.id_to_arm[cam_id]
            if arm in detections:
                detections[arm] = int(cam["detections"])
        approach_state = {a.approach_name: a for a in state.approaches}
        # observe() does not return the records themselves; their per-camera count is in diag.
        track_ids = {a: [] for a in ARMS}
        for cam_id, cam in diag["per_camera"].items():
            arm = self.id_to_arm[cam_id]
            if arm in vehicles:
                vehicles[arm] = int(cam["vehicle_records"])
                self.unique_tracks[arm].update(cam["vehicle_record_ids"])
                track_ids[arm] = list(cam["vehicle_record_ids"])
        queue_norm = {a: float(approach_state[a].queue_length) for a in ARMS}
        for a in ARMS:
            # StateExtractor: lane queue = queued(<0.1 m/s) / (50 * 0.4), clipped to 1 per
            # lane; the approach sums its inbound lanes. Invert that for a rough count.
            queued[a] = round(queue_norm[a] * 20.0, 1)

        now_aspects = self.aspects_now(clock) if self.signal_driven else aspects
        latency_ms = (time.perf_counter() - t0) * 1000.0
        self.latencies.append(latency_ms)
        row = {
            "step": self.step_index,
            "t_s": round(clock, 4),
            # In force from this instant on (after any decision taken at this step).
            "aspects": {a: now_aspects[a] for a in ARMS},
            "north_aspect": now_aspects["North"],
            "green_arms": [a for a in ARMS if now_aspects[a] == "green"],
            # What the observation fed to the model saw (before this step's decision).
            "aspects_observed": {a: aspects[a] for a in ARMS},
            "signal_mode": signal.mode if self.signal_driven else None,
            "vehicles": {"detections": detections, "tracked_records": vehicles,
                         "unique_tracks_so_far": {a: len(self.unique_tracks[a]) for a in ARMS},
                         "note": "detections = accepted YOLO boxes >= 0.25 conf in the frame; "
                                 "tracked_records = track-backed VehicleRecords (all directions)"},
            "queue": {"normalised": {a: round(queue_norm[a], 4) for a in ARMS},
                      "approx_vehicles": queued,
                      "note": "normalised = StateExtractor ApproachState.queue_length (inbound, "
                              "speed<0.1 m/s, uncalibrated); approx_vehicles = normalised x 20 "
                              "(lane capacity 50 x 0.4), rough"},
            "density": {a: round(float(approach_state[a].vehicle_density), 4) for a in ARMS},
            "time_since_last_green": {a: round(float(approach_state[a].time_since_last_green), 4)
                                      for a in ARMS},
            "decision_point": decision is not None,
            "decision": decision,
            "latency_ms": round(latency_ms, 2),
            "perception_latency_ms": round(float(diag["latency_ms"]), 2),
        }
        if self.live:
            row["mode"] = self.mode
            row["track_ids"] = track_ids
        self.step_index += 1
        self.last_t = clock
        return row

    def _apply(self, phase: int, mask: np.ndarray, clock: float, switching: bool) -> str | None:
        try:
            if switching:
                self.signal.clear_then(phase, HOLD_GREEN_S, mask)
            else:
                self.signal.change(phase, HOLD_GREEN_S, mask)
            self.signal.advance(0.0)  # start the yellow now, not on the next frame
        except Exception as exc:  # never repair silently; log and hold
            error = f"{type(exc).__name__}: {exc}"
            self.failures.append({"t_s": clock, "error": error})
            return error
        return None

    def _current(self) -> str | None:
        s = self.signal
        return PHASE_NAMES[s.active_phase_index] if s.mode == self.SignalProgram.GREEN else None

    def _decide(self, result: dict, state, aspects: dict, clock: float, switching: bool) -> dict:
        cfg, masks = self.cfg, self.masks
        if self.mode == "ppo":
            import torch

            current = self._current()
            obs = self.obs_normalizer.normalize(result["vector"], update=False)
            obs = np.where(self.untrained, 0.0, obs).astype(np.float32)
            kwargs = {"env_idx": 0}
            if cfg.get("legal_mask") == "enabled":
                kwargs["action_mask"] = masks
            with torch.no_grad():
                proposed = np.asarray(self.agent.select_action_deterministic(obs, None, **kwargs),
                                      dtype=np.int64).reshape(-1)
            executed = proposed.copy()
            override = {"overridden": False, "action_changed": False, "rule": None}
            if self.governor is not None:
                executed, override = self.governor.decide(proposed, state, {
                    "green_phase_names": list(PHASE_NAMES), "duration_map": DURATION_MAP,
                    "current_green_name": current})
                executed = np.asarray(executed, dtype=np.int64).reshape(-1)
            phase = int(executed[0])
            error = None
            if cfg.get("legal_mask") == "enabled" and not masks[phase]:
                error = "ValueError: governed action violates the legal mask"
                self.failures.append({"t_s": clock, "error": error})
            else:
                error = self._apply(phase, self.service_mask, clock, switching)
            self.feedback_pending = self.governor is not None
            if override.get("overridden"):
                self.overrides += 1
            decision = {
                "controller": "ppo",
                "current_phase": current,
                "proposed_action": proposed.tolist(),
                "proposed_phase": PHASE_NAMES[int(proposed[0])],
                "governed_action": executed.tolist(),
                "governed_phase": PHASE_NAMES[phase],
                "phase_green_arms": self.phase_arms[PHASE_NAMES[phase]],
                "switch": switching or PHASE_NAMES[phase] != current,
                "override": bool(override.get("overridden")),
                "action_changed": bool(override.get("action_changed")),
                "override_rule": override.get("rule"),
                "requested_duration_index": int(executed[1]),
                "requested_duration_s": DURATION_MAP[int(executed[1])],
                "proposed_duration_s": DURATION_MAP[int(proposed[1])],
                "duration_used_for_timing": False,
                "error": error,
            }
        elif self.mode == "lqf":
            from src.baselines.demand import phase_demand_scores

            current = self._current()
            by_name = {a.approach_name: a for a in state.approaches}
            arm_queues = {a: float(by_name[a].queue_length) for a in ARMS}
            pick = lqf.choose(arm_queues, current, self.phase_arms,
                              {n: bool(m) for n, m in zip(PHASE_NAMES, masks)}, PHASE_NAMES, ARMS)
            phase = PHASE_NAMES.index(pick["phase"])
            error = self._apply(phase, self.service_mask, clock, switching)
            # Diagnostic only: what the PPO repo's movement-group LQF would pick here.
            repo_scores = [round(float(x), 4) for x in phase_demand_scores(state)]
            repo_phase = max(range(len(repo_scores)), key=lambda i: (repo_scores[i], -i))
            decision = {
                "controller": "lqf",
                "current_phase": current,
                "phase": pick["phase"],
                "phase_green_arms": self.phase_arms[pick["phase"]],
                "switch": switching or pick["phase"] != current,
                "winner_arm": pick["winner"],
                "queues_normalised": pick["queues"],
                "queues_approx_vehicles": {a: round(v * 20.0, 1) for a, v in pick["queues"].items()},
                "tied_arms": pick["tied"],
                "tie_rule": pick["tie_rule"],
                "repo_lqf_phase": PHASE_NAMES[repo_phase],
                "repo_lqf_scores": dict(zip(PHASE_NAMES, repo_scores)),
                "error": error,
            }
        elif self.rr_source == "cycle":
            decision = self._decide_rr_cycle(clock, switching)
        else:
            greens = [a for a in ARMS if aspects[a] == "green"]
            decision = {"controller": "assumed_round_robin", "label": ASSUMED_LABEL,
                        "green_arms": greens}
        return decision

    def _decide_rr_cycle(self, clock: float, switching: bool) -> dict:
        """Live round robin: the next arm of West -> East -> South gets green (one arm only)."""
        current = self._current()
        green = [a for a in ARMS if self.signal.aspects()[a] == "green"]
        if not switching and green == [RR_ORDER[self.rr_next - 1]] and self.signal.green_elapsed < 1e-6:
            # This arm's green has only just started (t=0: West, as in assumed_signals.csv): keep it.
            return {"controller": "round_robin", "label": ASSUMED_LABEL, "current_phase": current,
                    "phase": current, "phase_green_arms": green, "green_arms": green,
                    "switch": False, "error": None}
        if switching and len(green) == 1 and green[0] in RR_ORDER:
            # Entering round robin: continue the cycle after the arm that is green now.
            self.rr_next = (RR_ORDER.index(green[0]) + 1) % len(RR_ORDER)
        arm = RR_ORDER[self.rr_next]
        self.rr_next = (self.rr_next + 1) % len(RR_ORDER)
        phase = self.arm_phase[arm]
        mask = np.zeros_like(self.service_mask, dtype=bool)
        sources = ("North", "South") if phase < 2 else ("East", "West")
        mask[phase, sources.index(arm)] = True
        error = self._apply(phase, mask, clock, switching=True)  # every round-robin step clears
        return {"controller": "round_robin", "label": ASSUMED_LABEL, "current_phase": current,
                "phase": PHASE_NAMES[phase], "phase_green_arms": [arm], "green_arms": [arm],
                "switch": True, "error": error}
