# Bridge: PPO repo → Smart Traffic UI

Runs the PPO repo's video replay (YOLO26n perception → StateExtractor → controller →
SignalProgram) on the Chennai T-junction clips for three controllers — the PPO model (with the
safety governor), Longest Queue First, and an assumed round-robin cycle — and turns the result
into the static JSON the UI reads from `public/data/nodes/<node_id>/` (`node_id: J1` in
`config/bridge.yaml`; the network itself is `public/data/nodes.json`).

**Model code:** `engine/smart_traffic_ppo/` in this repo: a byte-for-byte copy of the 48 files
the pipeline opens or imports from Santhosh's PPO repo (`src/` code, `configs/camera_yolo26.yaml`,
`configs/deployed_models.json`, the deployed rush_hour checkpoint, `yolo26n.pt`,
`lane_weight.pt`), taken from commit `dfd7c5ec02a8eb94858c7c1cd9c858b863feedad`
("Add the paper, updated with every scenario and the ground-truth check"). `engine/ENGINE_SOURCE.md`
lists every file with its SHA-256; `run_replay.py` and the live server check them all before they
run (`config/bridge.yaml` `code_source: engine`). `scripts/sync_engine.py` re-copies the list
from the PPO repo (refusing a dirty one); see the top-level README, "Updating the model".

**PPO repo:** `C:\Users\Juju\Desktop\Smart-Traffic-PPO` (path set once in
`config/bridge.yaml`, key `ppo_repo`; env `PPO_REPO` overrides), read-only. Only
`sync_engine.py`, `swap_model.py` and `convert.py` read it; `convert.py` reads the SUMO results
at the pinned `ppo_commit` with `git show`.

Every process that runs the engine code has `PYTHONDONTWRITEBYTECODE=1` (no `__pycache__` in
`engine/`) and `STS_RESULTS_DIR`, `STS_LOGS_DIR`, `STS_SUMO_FILES_DIR` (and Ultralytics'
`YOLO_CONFIG_DIR`) pointing into `bridge/out/ppo_runtime/`.

**Live:** `run_live.ps1` / `run_live.sh` start `server/run.py`, which runs the same per-step
pipeline (`pipeline.py`, shared with `run_replay.py`) on the clips in real time; see the
top-level README, "Running live".

## Model

The model comes from the PPO repo's **deployment manifest**,
`smart_traffic_ppo/configs/deployed_models.json`: the entry named by its `default_scenario`
(at dfd7c5e: `rush_hour` → `ppo_rush_hour_mlp_aligned_rand_101_final.pth`), or the one named by
`--scenario`. `deployed_model.py` reads the file directly; no checkpoint file name is written
anywhere in the bridge. The manifest's SHA-256 and the chosen entry are recorded in each run's
`manifest.json` and in `public/data/run_info.json`.

The checkpoint is loaded from engine/ (the deployment manifest is copied there too), always with `device="cpu"` (the rush_hour
checkpoints store `"cuda"`).

### Reward label

`reward_label.py` reads the checkpoint's stored `reward_config`:

| Label | Stored reward | Source in the PPO repo |
|---|---|---|
| `ALIGNED` | queue_weight 4.0, throughput_weight 20.0, emergency_weight 1.0, emergency_delay_weight 0.5, gridlock_weight 0.0, max_wait_penalty 1.0, queue_scale 1.5 | `configs/reward.yaml` |
| `ALIGNED (high-demand)` | the same, with queue_scale 2.5 | `configs/reward_high_demand.yaml` (heavy, video_detrac) |
| `OLD` | anything else, or none | |

Only `OLD` outputs are provisional; the UI shows the "Provisional — old-reward model" badge for
them and nothing for either aligned label.

### What the bridge deliberately overrides

The bridge replays **our** T-junction at **our** cadence, not the setup the checkpoint was trained
or deployed with. Each override is printed at start-up and listed under `overrides` in
`manifest.json` (and, where the value changes, in `run_info.json`):

| Field | Stored | Used by the bridge |
|---|---|---|
| checkpoint `ppo_config.device` | `cuda` (rush_hour) | `cpu` |
| checkpoint `intersection_config.adjacency` | 4-arm, all ones | T-junction, North row/column zero |
| checkpoint `intersection_config.roads` | DETRAC road_1–4 | our four clips (North blank) |
| checkpoint `intersection_config.camera_config` | `configs/camera_pi.yaml` | `configs/camera_yolo26.yaml` |
| checkpoint `intersection_config.decision_cadence` / `control_period_s` | `phase-end` / 5 s | fixed 30 s |
| checkpoint `intersection_config.signal_output`, `lane_order` | | not used (no device) |
| manifest `runner_contract.decision_cadence` | `phase-end` | fixed 30 s |

Kept as the contract requires: `untrained_inputs: neutralize` and `state_dim: 131` (checked against
the manifest's `runner_contract`; a mismatch stops the run).

### evaluate_video_replay.py and the manifest

Since 9e93789 the PPO repo's `evaluate_video_replay.py` reads the manifest while building its
argument defaults, even when `--model` is passed, so it fails if the manifest is not in the
configs directory. The bridge does not run that script: `runner/run_replay.py` imports
`src.deployment.video_replay.PerceptionObservationAdapter` and the checkpoint helpers directly,
and reads the manifest itself. `STS_CONFIGS_DIR` is never redirected, so any PPO code that does
look for the manifest finds his own file.

### Swapping models

```bash
cd bridge
.venv/Scripts/python scripts/swap_model.py                     # manifest default (rush_hour today)
.venv/Scripts/python scripts/swap_model.py --scenario normal   # another manifest entry
.venv/Scripts/python scripts/swap_model.py --checkpoint "C:\path\to\file.pth"   # hand-delivered file
```

This prints the reward label (a loud warning if it is OLD), re-runs the PPO replay on the full
clip (about 18 min on this laptop's CPU: 1077 s on 2026-10-18), re-runs `convert.py` and prints a summary. The
round-robin run does not depend on the model and is reused. `--checkpoint` copies the file into
`bridge/models/` (git-ignored) first; manifest entries are loaded in place. `--max-seconds 60`
gives a quick check (convert then accepts the partial run: run again without it before
committing); `--no-run` only picks and labels.

## Junction and signals

- T-junction, three arms: West (`videos/approach_west.mp4`), East (`approach_east.mp4`),
  South (`approach_south.mp4`). No north road.
- The model needs four cameras, so North is a blank black clip and its adjacency row and
  column are zero (`config/replay_tjunction.yaml`).
- With `drive_side: left` the PPO repo's `phase_topology.phase_component_mask` gives:

  | Phase | Green arms |
  |---|---|
  | NS-through | South |
  | NS-protected | South |
  | EW-through | East + West |
  | EW-protected | West |

  So two arms can be green together (EW-through), and East is never green alone.
- **Decision cadence:** fixed, every `decision_interval_s` = 30 s of clip time. At each decision
  the policy (legal mask on, governor on, untrained inputs neutralised) picks a phase. Same phase
  → the green continues, no yellow. Different phase → 3 s yellow, 2 s all-red, then the new green.
  The model's duration output is logged (`requested_duration_s`) but never used for timing.
- **Assumed signal timing (no signal visible in footage):** `data/assumed_signals.csv`, one row
  every 5 s for 0–600 s (`t_s,west,east,south,note`, note = `assumed`). West → East → South,
  each 25 s green + 5 s clearance (3 s yellow + 2 s all-red), 90 s cycle, one arm non-red at a
  time. Used as the round-robin controller and for the PPO run's initial signal state
  (West green at t = 0) and time-since-green inputs.

## Controllers (`run_replay.py --mode`)

| Mode | Who picks the green | Interval | Governor |
|---|---|---|---|
| `ppo` | the deployment-manifest PPO model | `decision_interval_s` (30 s) | on |
| `lqf` | the arm with the longest queue estimate | `lqf_interval_s` (30 s) | not used |
| `round_robin` | `data/assumed_signals.csv` (assumed timing) | fixed cycle | not used |

**Longest Queue First** is the rule a traffic officer applies by eye, implemented in `lqf.py`.
Every `lqf_interval_s` it reads each arm's `queue_length` from the same StateExtractor state the
model sees (normalised, uncalibrated) and gives green to the legal phase serving the arm with the
longest queue. Same arm still longest (it is already green) → the green is extended, no yellow;
otherwise 3 s yellow + 2 s all-red, then the new green. Deterministic tie-breaks: queues are
compared rounded to 4 decimals; a tied arm that is green now wins (with every queue at 0 the
current green just continues), then West, East, South; among the legal phases serving the winner,
the one serving the most total queue, then the lower index — so West or East → EW-through,
South → NS-through. Each decision records the queues, the winning arm and the tie rule.

The PPO repo's `src/baselines/longest_queue.py` is **not** reused: it scores the four NS/EW
movement groups, splits each approach's queue by `trajectory_pattern` (a camera-estimated turn
share, uncalibrated here) and applies no legality mask, so it picks the group with the largest
summed demand rather than the arm with the longest queue. Its pick is logged next to ours
(`repo_lqf_phase`); on the J1 footage the two agree on 19 of 20 checks. The paper notes that LQF
can starve quieter arms (§5.3); the dashboard shows each arm's longest red for every mode.

## Calibration

Postponed. `config/calibration.yaml` holds every calibration value (the PPO repo's defaults)
with `TODO(calibration)` comments; all outputs are labelled **uncalibrated**. Speeds are pixel
based with an assumed 25 px/m, "inbound" means moving down the image, and queue counts are
rough.

## How to reproduce

Everything in `public/data/nodes/J1/` comes from three replay runs (PPO, LQF, round robin) and
the PPO repo's result files at the pinned commit. `public/data/nodes.json` is hand-written config.

1. **PPO repo** at the pinned commit, clean, with LFS files:
   `git -C <ppo_repo> rev-parse HEAD` must print `dfd7c5ec02a8eb94858c7c1cd9c858b863feedad` and
   `git -C <ppo_repo> status --porcelain` must print nothing. The checkpoints are Git LFS files
   (`git lfs pull` in the PPO repo, once).
2. **Venv** with the exact versions used (Python 3.11.9, Windows, CPU):
   ```bash
   cd bridge
   py -3.11 -m venv .venv
   .venv/Scripts/python -m pip install -r requirements.txt
   .venv/Scripts/python scripts/check_imports.py
   ```
3. **Media** (needs ffmpeg; the source clips go in `videos/`, they are not in git):
   `.venv/Scripts/python scripts/prepare_media.py`
4. **All three replays, then convert** (about 1 h; ~18 min per replay on this laptop):
   ```powershell
   powershell -ExecutionPolicy Bypass -File run_all.ps1     # Windows
   ```
   ```bash
   ./run_all.sh                                             # Git Bash / Linux
   ```
   Pass a scenario (`-Scenario normal` / `./run_all.sh normal`) for another manifest entry.
5. **Convert only** (no replay, seconds): `convert.py` regenerates every file, including
   `simulation_metrics.json`, from the newest full run of each mode:
   `.venv/Scripts/python convert.py`. Without a full LQF run it marks LQF unavailable and writes
   no `lqf_timeline.json`; it never invents LQF data.
6. **Tests:** `.venv/Scripts/python -B -m pytest -q -p no:cacheprovider tests`

`convert.py` is deterministic: its output depends only on the run folders, the bridge config and
the pinned PPO commit (no wall-clock time, no local paths; `generatedAt` is the newest run's own
timestamp). Running it twice gives byte-identical JSON (checked on 2026-10-18 for all six files).

### Seeds and remaining nondeterminism

- Every replay seeds Python's `random`, NumPy and torch with `seed` (bridge.yaml, 0) and pins
  torch to `torch_threads` (4) intra-op threads.
- The policy acts deterministically (`select_action_deterministic`: argmax, no sampling), the
  normaliser is frozen, and the governor, LQF and SignalProgram are deterministic.
- **Still nondeterministic across machines:** YOLO26n and the policy run float32 on the CPU, so a
  different CPU, BLAS build or thread count can change low-order bits of detection scores. A box
  near the 0.25 confidence threshold or a near-tie between two phases can then flip, which would
  change detections, tracks or a decision. On the same machine with the same thread count, the
  replay is expected to repeat exactly; across machines, expect small differences in vehicle counts.
- Wall-clock fields (`created_at`, latency, `wall_time_s`) differ every run; they reach
  `public/data/` only as `generatedAt` and latency figures.
- Config files are hashed when a replay starts, so an edit made while it runs is not recorded as
  the file it used.
- `converterSha256` hashes `convert.py` with line endings normalised to LF, so a Windows
  checkout with `core.autocrlf=true` gives the same value.

### What run_info.json records

Node id, which modes have a run, model file name (no local path), its SHA-256, reward label and
reward file, the manifest path, SHA-256 and chosen entry, PPO commit, bridge commit for the PPO and
the LQF replay (and whether `bridge/` had uncommitted changes when the PPO replay ran),
`convert.py` SHA-256, SHA-256 of every config file the replay used, seeds and torch threads, the
PPO and LQF intervals and clip length, every overridden field and the cadence note, camera inputs,
calibration status, fail-safe status, and package versions.

## Commands

```bash
cd bridge
.venv/Scripts/python scripts/check_imports.py           # imports + phase topology
.venv/Scripts/python scripts/prepare_media.py           # CSV, normalised clips, blank North (needs ffmpeg)
.venv/Scripts/python runner/run_replay.py --mode ppo --max-seconds 60          # smoke test
.venv/Scripts/python runner/run_replay.py --mode ppo [--scenario S]            # full clip
.venv/Scripts/python runner/run_replay.py --mode lqf                           # full clip
.venv/Scripts/python runner/run_replay.py --mode round_robin                   # full clip
.venv/Scripts/python convert.py                         # -> ../public/data/nodes/<node_id>/*.json
.venv/Scripts/python scripts/check_alignment.py         # originals vs normalised clips at 0/300/590 s
.venv/Scripts/python -B -m pytest -q -p no:cacheprovider tests
```

## Outputs

`bridge/out/` (git-ignored):

- `videos/` – normalised clips (1280x720, 30 fps CFR, H.264, 600 s) + `north_blank.mp4` +
  `media_report.json`. The originals in `videos/` are never modified. Trimming only removes the
  tail, so clip second *t* is the same moment in the original and the normalised file.
- `lanes/` – lane geometry caches written by the PPO repo's CameraBridge on first sight.
- `<mode>_<timestamp>/trace.jsonl` – one row per perception step (6 Hz): clip time, aspects per
  arm, green arms, vehicles per arm (detections, tracked records, unique tracks), queue per arm
  (normalised StateExtractor value and a rough vehicle count, both labelled), decision fields
  (PPO: proposed / governed phase, override + rule, requested duration; LQF: queues compared,
  winning arm, tie rule, the PPO repo's LQF pick), latency.
- `<mode>_<timestamp>/manifest.json` – checkpoint path + sha256 + reward label, deployment
  manifest sha256 + entry, overrides, seeds, bridge and PPO commits, config hashes, full config,
  calibration status, cadence, clip durations, timings, package versions.
- `ppo_runtime/` – where the PPO code's own logs/results/settings would go.

`public/data/nodes/<node_id>/` (committed, read by the UI's StaticDataSource):
`ppo_timeline.json`, `lqf_timeline.json`, `round_robin_timeline.json` (with the cycle),
`observed_metrics.json`, `simulation_metrics.json`, `run_info.json`.

## What the numbers mean

The footage is recorded, so the replay is **open loop**: the signals the controllers choose do
not change the video. The dashboard therefore keeps two separate sections:

- **Observed on Chennai footage** – what our runs actually output, for the selected mode:
  vehicles detected per arm, decisions, switches per hour, green/yellow/red share per arm, the
  longest red per arm, governor overrides (PPO), why each arm won (LQF). It cannot show which
  controller moves traffic better.
- **Simulation (SUMO)** – copied from the PPO repo at the pinned commit, every number with its
  source file: the rush_hour benchmark against longest queue first and fixed time
  (`research/results/aligned_rand.md`, CIs from `results/retrain_compare/rush_hour.md`), old vs
  aligned models per scenario (`RETRAIN_RESULTS.md`, CIs from `results/retrain_compare/*.md`), the
  deployed model across scenarios (`results/cross_scenario/MATRIX.md`, means only) and SUMO's own
  measurements (`results/ground_truth/*.md`). The wording is generated from the numbers: rush_hour
  throughput *matches* longest queue first (overlapping CIs), longest queue first keeps the shorter
  per-decision queue, and the ground-truth count uses the PPO repo's rule. heavy and video_detrac
  are marked as the high-demand reward. The PPO repo's scenario results are still being refined
  for the paper.
