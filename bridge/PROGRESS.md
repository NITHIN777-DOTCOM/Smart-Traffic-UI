# Bridge progress log

Unattended run started 2026-10-16 17:05 IST. Times are wall-clock IST.

## Steps

| # | Step | Status | Started | Time taken |
|---|------|--------|---------|------------|
| 0 | Setup (venv, torch CPU, PPO requirements, import check) | done | 17:07 | ~21 min (torch 7 min, other packages 11 min) |
| 1 | assumed_signals.csv, normalised clips, blank North | done | 17:09 | 22.5 min (ffmpeg, overlapped setup) |
| 2 | T-junction replay config + calibration.yaml | done | 17:12 | ~5 min |
| 3 | run_replay.py, smoke test, full runs | done | 17:15 | smoke: 60 s of clip = 114 s wall alone; full: 600 s of clip = 35 min wall per mode, both in parallel (17:38-18:13) |
| 4 | convert.py → public/data | done (11 tests pass) | 17:20 | conversion < 2 s |
| 5 | swap_model.py | done (copy + label tested; full path = run_replay + convert) | 17:22 | |
| 6 | UI changes | done; build + lint pass, checked in the browser | 17:20 | ~1 h incl. checks |
| 7 | Final checks, push | done | 18:14 | ~10 min |

## Log

- 17:05 PPO repo `git status --porcelain` empty at start. HEAD `6071e3dd558ce3e771a5f7950b2f8cb35cac7fb7`.
- 17:05 UI repo had 5 uncommitted files (traffic.ts loop-jump fix, mock timeline last green,
  sim.ts last-cycle fit, junction.css / app.css scrollbar fixes) that predate this work.
  **Decision:** committed them unchanged as a separate commit (3d732a6) so the bridge commits
  only carry bridge changes and the files I edit later don't mix authorship.
- 17:06 `py -3.11 -m venv bridge/.venv`; torch from https://download.pytorch.org/whl/cpu
  (torch 2.14.1+cpu), then requirements.txt packages minus the edge-deployment ones
  (onnx, onnxscript, onnxruntime, pyserial) which the replay pipeline never imports.
- 17:09 Started prepare_media.py with the system Python 3.14 (stdlib + PyYAML only) so the
  encode overlaps the venv install. Video settings: scale 1280x720 bicubic, fps=30 (CFR),
  libx264 CRF 23 preset medium, yuv420p, no audio, `-t 600`. Shortest source is East at
  600.1 s → trimmed to 600 s.
- 17:25 venv ready. Versions: torch 2.14.1+cpu, torchvision 0.29.1+cpu, ultralytics 8.4.178,
  opencv-python 5.0.0, numpy 2.4.6, Python 3.11. No pin conflicts (requirements.txt only has floors).
  Install took ~18 min wall (torch 17:07-17:15, rest 17:15-17:25); the media encode overlapped it.
- 17:27 `scripts/check_imports.py`: video_replay, StateExtractor, checkpoint/PPO, governor,
  SignalProgram and phase_topology all import. PPO status clean before/after.
- 17:27 **Phase topology verified** (`phase_component_mask`, adjacency with North row/col zeroed,
  drive_side left): NS-through → South only; NS-protected → South only; EW-through → East + West;
  EW-protected → West only. All four phases stay legal. Matches the expected behaviour.
  Consequence: no phase gives East alone, so the UI needs multi-arm greens (done: `arms: Arm[]`).
- 17:28 PPO tests: ran only the write-free subset (test_signal_program, test_adjacency,
  test_yolo26_replay) from bridge/out with `-B -p no:cacheprovider --rootdir bridge/out` and the
  STS_* output redirects: **24 passed**. Skipped the rest: several tests use tmp/model/results dirs or
  subprocesses and I can't guarantee they write nothing into the repo. `git status --porcelain
  --ignored` in the PPO repo shows only the pre-existing `.claude/` before and after.
- Decision: Ultralytics settings are redirected with YOLO_CONFIG_DIR to bridge/out/ppo_runtime/
  (otherwise it writes to the user profile; never into the PPO repo either way).
- Decision: replay config is a template (bridge/config/replay_tjunction.yaml); the runner fills
  in absolute paths to bridge/out/videos and bridge/out/lanes and writes the resolved copy into
  the run folder. Lane caches go to bridge/out/lanes/ (the repo's DETRAC lane caches are for
  960x540 views of other roads, so they are not reused).
- Decision: SignalProgram is used with min_green 0 and a very long max_green/requested green so the
  bridge's fixed 30 s cadence owns every switch; `advance(0)` right after a switching request makes
  the yellow start exactly at the decision time. The remaining-phase-time input is
  (time to next decision)/60 s, 60 s being the repo replay profile's max_green.
- Decision: time-since-green at t=0 is seeded from the assumed timing (East last green ended
  at -35 s, South at -5 s, West green at 0, North never) by setting StateExtractor's per-approach
  last-green clock after reset (in-process only).
- 17:31 Media done: West/East/South/North all 1280x720, 30/1 fps, 18000 frames, 600.00 s
  (`bridge/out/videos/media_report.json`). East re-encodes to 286 MB at CRF 23 (noisy source);
  it is git-ignored so size doesn't matter. Total encode 1349 s.
- 17:31 Confirmed `ppo_normal_mlp_best.pth` (sha256 c9dbdb0c…, episode 300) stores the OLD reward:
  queue_weight 2.0, throughput_weight 5.0, emergency_weight 20.0, emergency_delay_weight 2.0,
  gridlock_weight 3.0, max_wait_penalty 2.0, queue_scale 3.0 → everything from it is provisional.
- 17:32 Smoke test (60 s, PPO): ran first time. 360 steps, 2 decisions, ~300 ms/step (4 cameras),
  first step 5.4 s (model warm-up). Notes:
  - Ultralytics auto-installed `lap==0.5.13` (ByteTrack dependency) into **bridge/.venv** on first
    use. Nothing touched the PPO repo; added `lap` to the README install line.
  - The PPO repo's lane model finds no lane markings in these views, so no lane cache is written
    and CameraBridge uses its synthetic "toward_point" ROI (as designed for cropped views).
  - Fix: trace rows recorded the aspects from *before* the decision taken at that step; now
    `aspects` = in force from that instant, `aspects_observed` = what the model's input saw.
- 17:35 Smoke for both modes in parallel: 2.2 steps/s each (vs 3.1 alone) → parallel is faster
  overall. Converter on the smoke runs: segments, shares and run_info as expected.
- 17:38 Full-clip runs started, PPO and round robin in parallel.
- 17:39 UI dev server + browser starved the CPU (requests hung, replays slowed to 1.4 steps/s);
  stopped it until the runs finish.
- 17:44 `scripts/check_alignment.py`: the UI plays the ORIGINAL clips, perception saw the
  normalised ones. Frame-by-frame at 0/300/590 s (ffmpeg accurate seek, as the browser seeks),
  offset 0 is the best match for every arm (mean abs diff 0.4–1.2 grey levels; ±0.2 s gives
  2.5–44). Trimming only removed the tail, so clip time t is the same moment in both.
  (OpenCV's msec seek is approximate on the VFR West original and wrongly showed +0.2 s at 590 s.)
- 18:13 Full runs finished: 3600 steps each (600 s of clip), PPO 2099 s wall, round robin
  2105 s wall, mean 581 ms/step while both ran (p95 ~1.1 s). PPO repo status clean after each.
  Perception is identical in both modes (same unique-track counts: West 689, East 1012, South 740).
- 18:14 `convert.py` → public/data. PPO (OLD reward) result: 20 decisions, all switches, strictly
  alternating NS-through (South) ↔ EW-through (West + East); never EW-protected, never an
  extension; asked for 30 s at 19 decisions and 15 s once. One governor override: rule 1
  "all lanes empty" at 6:00 (the inbound filter saw ~no queued/dense traffic that instant; this
  is the uncalibrated "moving down the image" direction rule at work, see TODOs). Round robin:
  20 greens, 19 switches (114/h) vs PPO 20 switches (120/h).
- 18:16 Browser check (dev server, DOM read because the pane was hidden): Control shows the
  provisional badge, placeholder device status, replay wording and the assumed-timing label; the
  switch flips between the PPO and round-robin timelines. Live Junction at 0/300/590 s: video
  currentTime = clock time, signal heads/feed chips/decision card match the trace in both modes,
  West + East green together during EW-through. Dashboard renders both labelled sections,
  "Model used" line and citations. Fixed: decision card said "next signal change" counting to the
  next green; now "Yellow in N s".
- 18:17 `check_alignment.py` with the full timelines: ALIGNED; PPO at 0 s yellow West (switched
  away at once), 300 s yellow West+East, 590 s green West+East; round robin 0 s green West,
  300 s green East, 590 s green East — identical to the raw traces.
- 18:20 Final PPO repo check: `git status --porcelain` empty, `--ignored` only the pre-existing
  `.claude/`, HEAD still 6071e3d.

## Final summary

**Works**
- Bridge venv (Python 3.11, CPU torch) imports the PPO repo's replay stack read-only; the PPO
  repo stayed clean at every check (start, after every model run, end).
- `assumed_signals.csv`, normalised 600 s clips + blank North, T-junction replay config,
  uncalibrated `calibration.yaml` with TODOs.
- `runner/run_replay.py --mode ppo|round_robin` on the fixed 30 s cadence, trace + manifest.
- `convert.py` → `public/data/*.json`; 11 converter tests pass.
- `scripts/swap_model.py --checkpoint <path>` (copy + reward label tested; replay + convert path
  is the same code the full runs used).
- UI: `arms: Arm[]` with two-arm greens, StaticDataSource as default (mock/api still build),
  Control switch picks the timeline, dashboard with the two labelled sections, provisional
  badge, assumed-timing labels, placeholder device status. `npm run build` and `npm run lint` pass.

**Provisional**
- Every model output comes from `ppo_normal_mlp_best.pth` (OLD reward, episode 300). The UI shows
  "Provisional — old-reward model" until an ALIGNED checkpoint is swapped in.
- Camera calibration is postponed: speeds use an assumed 25 px/m, "inbound" = moving down the
  image, queue counts are rough. Labelled "uncalibrated" everywhere.
- The round-robin timing is assumed (no signal visible in the footage).
- Open loop: the Observed section cannot show PPO beating round robin; the SUMO section is
  copied from the PPO repo's research results (not re-run).

**Run times**: setup ~21 min, media 22.5 min (overlapped), smoke runs 2-3 min, full runs 35 min
(both modes in parallel), conversion < 2 s. A swap_model full run alone should take ~20 min
(3.1 steps/s alone).

**What you need to do**
1. When the aligned checkpoint arrives: `cd bridge` then
   `.venv/Scripts/python scripts/swap_model.py --checkpoint <path>`, check that it prints ALIGNED,
   check the UI, commit `public/data/*.json`.
2. Calibration: fill the TODOs in `bridge/config/calibration.yaml` (direction rule /
   intersection point per arm first — it decides what counts as inbound), then re-run both modes.
3. Optional: the real capture time of the clips (`capture_start_time`, currently the repo's
   assumed Tuesday 08:00).

## 2026-10-18: aligned model from the deployment manifest (PPO repo dfd7c5e)

- PPO repo at `dfd7c5e`, clean before and after every run. Model chosen by
  `smart_traffic_ppo/configs/deployed_models.json` (sha256 d274bd74…, default_scenario
  `rush_hour`) → `ppo_rush_hour_mlp_aligned_rand_101_final.pth` (sha256 0a1d71f2…, episode 3000),
  reward label **ALIGNED**. Loaded on CPU (stored device `cuda`).
- Overrides logged in the run manifest: stored device, the checkpoint's intersection_config
  (4-arm DETRAC roads, `camera_pi.yaml`, phase-end / 5 s control period) and the manifest's
  phase-end cadence → our T-junction profile and fixed 30 s cadence. `untrained_inputs:
  neutralize` and state_dim 131 match the runner_contract.
- First full run (`ppo_20261018_202147`) completed, but convert failed: the override list shared
  its name with the governor-override counter, so the manifest stored `5` instead of the list.
  Fixed (06aa4ae) and re-ran `scripts/swap_model.py`: `ppo_20261018_204045`, 600 s of clip,
  1077 s wall (3.3 steps/s alone). The round-robin run `round_robin_20261016_173813` was reused.
- Determinism: the two full runs on this laptop (seed 0, 4 torch threads) have identical traces,
  3600/3600 rows equal apart from latency fields. Perception is also identical to the 2026-10-16
  run with the old model (111044 detections, same unique tracks), which used torch's default
  thread count.
- `convert.py` run twice into separate folders: all five JSON files byte-identical to each other
  and to `public/data/`; no local paths in any of them.

**Old model (ppo_normal_mlp_best.pth, OLD) vs aligned (rush_hour, seed 101), same footage**

| | Old | Aligned |
|---|---|---|
| Decisions | 20 | 20 |
| Switches / extensions | 20 / 0 | 14 / 6 |
| Proposed phases | NS-through 10, EW-through 10 (strict alternation) | EW-through 11, EW-protected 6, NS-protected 3 |
| Applied phases | NS-through 10, EW-through 10 | EW-through 11, NS-through 4, NS-protected 3, EW-protected 2 |
| Governor overrides | 1 (rule1 all-empty) | 5: rule4 no-consecutive-green ×4 (EW-protected → NS-through at 2:00, 4:00, 5:00, 7:30), rule1 all-empty ×1 (6:00, phase unchanged) |
| Green share West / East / South | 42 / 42 / 42 % | 59 / 51 / 29 % |
| Duration asked | 30 s ×19, 15 s ×1 | 15 s ×20 (logged only) |

The aligned model mostly holds EW-through (West + East) and extends it, never proposes
NS-through itself, and asks for 15 s every time, the same pattern the PPO repo's duration
diagnostic reports (15 s bucket on 92-98 % of decisions, greens held by re-selection). Of the 7
South greens, the model proposed 3 itself (NS-protected at 0:00, 1:00 and 6:00) and the governor's
rule4 produced 4 by replacing a proposed EW-protected (2:00, 4:00, 5:00, 7:30). Open
loop: this says what the model chose on this footage, not that it moves traffic better.

## 2026-10-18: UI v2 — LQF mode, mode selector, network page, live charts (branch feat/ui-v2)

Worked unattended on `feat/ui-v2` (from `v1-replay-aligned` = 11d708d, tag untouched; nothing
committed to or pushed to `main`). PPO repo at `dfd7c5e`, `git status --porcelain` empty at the
start, after the LQF run and at the end.

**Decisions**

- **LQF is the bridge's own rule, not the PPO repo's baseline.** `src/baselines/longest_queue.py`
  scores NS/EW movement groups split by `trajectory_pattern` (camera turn share, uncalibrated
  here), with no legality mask, so it maximises summed group demand rather than "the arm with the
  longest queue". `bridge/lqf.py` implements the arm rule; the repo controller's pick is logged per
  decision (`repo_lqf_phase`) and agrees on 19 of 20 checks on our footage.
- **Tie-breaks** (documented in `lqf.py`): queues rounded to 4 dp; a tied arm that is green now
  wins (all-zero → keep the green); then West, East, South; among legal phases serving the winner,
  most total served queue, then lower index. So West/East → EW-through, South → NS-through.
- **Initial state** for LQF = the same as PPO (West green at t = 0 from the assumed timing). The
  first check at 0:00 found East longest, so LQF switched EW-protected → EW-through with a
  clearance even though West stays green in both phases: the rule switches whenever the winner is
  not already green.
- **LQF run once, full clip** (`lqf_20261018_214038`, 600 s, 1084 s wall, first attempt). The PPO
  (`ppo_20261018_204045`) and round-robin (`round_robin_20261016_173813`) runs were reused.
- The running replay hashed config files at its *end*; to keep its record exact, `bridge.yaml`'s
  new `node_id` line was held back until the run finished, and `run_replay.py` now hashes configs
  at the start.
- **Data per node**: `public/data/nodes/J1/` (convert.py → `node_id` in bridge.yaml); the old
  `public/data/*.json` files are deleted; `public/data/nodes.json` is hand-written config.
- **Facts from data, not typed**: round-robin cycle (`round_robin_timeline.json` → `cycle`), clip
  length (`run_info.clipS`, the clock adopts it), PPO/LQF intervals, camera inputs label, the
  manifest cadence note, the governor note (from RETRAIN_RESULTS.md "--governor disabled"), seed and
  episode counts (parsed from retrain_compare's header).
- **Chart colours**: the arm tokens were re-stepped to differ in lightness (OKLab L 0.58 / 0.68 /
  0.86: `#008f8f`, `#b77be0`, `#ffc860`). Validated on the card surface with the dataviz validator:
  chroma, CVD (worst ΔE 12.2) and normal-vision (23.8) separation and contrast pass; the
  "lightness band" check flags the spread by design (it was asked for). Lines also differ in dash
  (solid / dashed / dotted).
- **Charts**: bins only appear once their window has completed (`completedBins`); the y axis is
  fixed for the whole clip (`niceAxis`) so it does not jump while growing; the chart components are
  memoised and get new data only when a bin completes, not on every 200 ms clock tick.
- **Mock source**: gained a simulated LQF timeline (sample data); its metrics still compare PPO and
  round robin only, and the mock dashboard says so when LQF is selected.
- **Phone width**: the network map keeps a readable minimum width and pans inside its card,
  starting centred on J1; the page itself never scrolls sideways. Node cards below the map carry
  the same information.
- Not done / out of scope: no real browser extension was available, so page checks ran in headless
  Chrome driven over the DevTools protocol (52 automated checks + screenshots read by eye).

**Behaviour on the J1 footage** (open loop: what each controller chose, not which moves traffic better)

| | PPO (aligned, rush_hour 101) | LQF | Round robin (assumed) |
|---|---|---|---|
| Decisions / checks / greens | 20 | 20 | 20 |
| Switches · extensions | 14 · 6 | 11 · 9 | 19 · — |
| Switches per hour | 84 | 66 | 114 |
| Green share West / East / South | 59 / 51 / 29 % | 55 / 55 / 36 % | 29 / 29 / 25 % |
| Longest red West | 32 s (0:03–0:35) | 62 s (1:03–2:05) | 62 s |
| Longest red East | 95 s (0:00–1:35, clip start) | 62 s (1:03–2:05) | 62 s |
| Longest red South | 117 s (8:03–10:00, clip end) | 92 s (2:03–3:35) | 62 s |

LQF's longest queue was South 8×, East 7×, West 5×; 2 ties (kept the current green). On this
footage LQF's longest red per arm (92 s) is shorter than PPO's (117 s, which runs into the clip
end), and round robin caps every arm at 62 s by construction.

**Checks**: bridge tests 20 passed; `npm run build` and `npm run lint` clean; convert run twice →
all six files byte-identical, and identical to `public/data/nodes/J1/`; no local paths; no banned
words in the data, the UI or the READMEs; 52/52 headless page checks at 1400 px and 390 px (network,
node control / live / dashboard, all three modes, persistence, keyboard selection, seeking, chart
growth, bin sizes, whole-clip toggle, tooltip, legacy redirects, planned-node empty state, reduced
motion, no console errors).

## 2026-10-18: "Why PPO?" panel (branch feat/ui-v2)

- Floating panel, outside `<Routes>`; follows the junction in the URL (else `defaultNode`). Data:
  `simulation_metrics.json` → `whyPpo` from `convert.py` (`why_ppo`), every value cited as
  `file:line @ dfd7c5e`, every sentence generated from the numbers.
- **Deviations from the requested wording, because the PPO repo's files do not support it:**
  - Slide 3: "with longer, steadier greens" → "with similar green runs (36.4 s vs 37.4 s)". PPO's
    mean green run (RETRAIN_RESULTS.md:41) is 1 s *shorter* than LQF's (line 42); the paper's
    table (paper.tex:741-742) has the same 36 s vs 37 s.
  - Slide 2: "strands vehicles on quieter arms" → "strands 85–363 vehicles per episode". The paper
    (paper.tex:685) says LQF "starves a movement while it keeps serving whichever queue is
    longest"; nothing says which arms.
  - Slide 2's chart shows vehicles halted per scenario; PPO is also lower in video_detrac, which
    the "4 of 6" rule excludes (larger entry queue). The bold labels mark the 4 counted, with the
    rule in a tooltip, so the chart and the sentence do not seem to disagree.
- Omitted (not in his files): fixed-time switching and green run; fixed-time ground truth.
- A mode change made anywhere now reaches every provider of that source (`onModeChange`), so the
  panel collapses as soon as LQF or round robin is chosen on the Control page.
- Charts are small inline SVG (no Recharts on every page); colours: PPO = accent, LQF `#b5b5b5`,
  fixed time `#6e6e6e` (>= 3.3:1 on the card), values labelled on the bars.
- Checks: convert twice → byte-identical; 40/40 panel checks (all four slides, prev/next, dots,
  arrow keys, Escape, persistence across in-app navigation to every page, collapse/expand
  remembered across reload, auto-collapse in LQF/RR, bottom sheet at 390 px, no console errors,
  no banned words) and the 52 earlier page checks still pass.

## 2026-10-19: UI v2 round 3 (branch feat/ui-v2, worked unattended)

Parts 1 (6fab7be, SUMO reference card) and 2 (782fe70, city map) were already committed and on
origin (`git push` said up to date).

### Part 3: traffic animation on Live Junction

- One simulation (`traffic.ts`) across the three arms and the box, drawn on **one** SVG layer
  (`TrafficLayer.tsx`) laid over the whole junction grid; geometry is measured from the road
  elements underneath. The old per-arm lanes, the fade-out into the box and the independent
  outgoing spawns are gone: every vehicle drives approach → Bezier path → exit lane, off-screen
  to off-screen.
- Vehicles: car / auto / bike / scooter / bus / lorry at ~14 px per metre with their own cruise
  speed, acceleration and braking (`vehicles.ts`); mix weights in `config/ui.ts`.
- Box entry: the front vehicle of each approach claims its path once it is within its braking
  distance + 40 px of the line, if its origin arm is green (or yellow and it cannot stop
  comfortably) and no claimed vehicle has a crossing/merging path. The conflict table is computed
  from the paths (lane centres closer than 44 px), not hand-written. Following uses any vehicle
  part within 24 px of the heading line, so it also covers merges in the exit lanes.
- **Added (not in the brief)**: a vehicle waiting 3 s at a green gets priority over conflicting
  approaches. Without it, in EW-through the West right-turners waited the whole 85 s green behind
  the steady East flow (seen in the first run), which read as "green but nothing moves".
- Deterministic: the simulation steps in fixed 1/60 s increments of *clip* time, reseeded from
  (seed, seek time) on every seek. To make that exact, the replay sources gained a synchronous
  `decisionAt(t)` (optional on `DataSource`; the API source has none and falls back to the latest
  decision). Checked: same seed twice → identical poses after 40 s; seed 7 → different.
- Debug: `?debug` shows seed / vehicle count / fps and "Reshuffle traffic", and exposes the
  engine as `window.__traffic` for the headless checks; `?seed=N` sets the seed.
- `.cell` (feed and decision cards) now sits above the traffic layer (z-index 3). Vehicles never
  reach the cards; this keeps the SVG under the videos.
- Checks (headless Chrome over CDP): 0 overlaps (oriented-box test every frame) and 0 vehicles
  removed while visible over 40 s in each of PPO / LQF / round robin; 0 vehicles entering on red;
  the flows look reasonable (EW-through 160–190 s: W straight 7, E straight 10, W right 2, E left 1).
- fps (rAF timing, 10 s): 60.0 at 1440×900 with data-driven traffic (13–24 vehicles); **60.0 with
  ~40 vehicles** (35–41, arms lengthened to 2300 px, denser inputs, videos removed), 0 frames
  over 20 ms. With the three 125 MB videos playing at 2400 px, headless Chrome's software decoder
  holds it at 30 fps *with or without* the traffic layer visible, so the drop is the videos, not
  the animation.

### Part 4: holographic city map + page backgrounds

- `map.json` now lists the river, 5 main roads and the pins; dense streets (jittered, warped
  lattice, links kept at 84 %, a few diagonals) and 1,500 lights are generated from seeds in the
  file, so it stays editable without hand-placing hundreds of streets. Thin streets keep 26 units
  clear of a `T-junction` pin so J1 reads as a T on the east-west road.
- One renderer, `HoloCityMap` (geometry cached per map object): streets as one path, lights as
  one path of round dots per colour/size (9 paths), glow as one blurred group.
- Network page: the city and a "marks" SVG (links, beacon rings, road pulses; its own layer)
  are tilted; tags, beacons and labels are upright HTML placed at the projected positions of
  anchor points (measured with getBoundingClientRect, re-measured on resize). The neighbour links
  run 22 units north of the main road because the road glow hid them on top of it.
- Backdrop on Control / Live / Dashboard (node layout only; the network page shows just its map).
  `body` lost its background (the page colour is on `html`) so the fixed z-index −1 layer shows.
- **Contrast**: measured text-over-backdrop at 1440×900 and 390×844 (text hidden, brightest 5 %
  of pixels behind each text run). Before the fix: 3.07:1 (dashboard note), 3.6:1 (commit hash
  line), 3.62:1 ("Show whole clip"). Fix: a dark backing (rgba of --bg, 0.9) right behind the
  headings/notes that sit on the backdrop. After: minimum 7.28:1 on all three pages, both widths.
  ("Seek …" scrub labels are visually hidden and excluded.)
- fps with the backdrop: 1440×900 59.8–59.9; ~40 vehicles (no videos) 60.0 with and without the
  backdrop (one cold first run read 55.5).

### Part 5: "Why PPO?" panel overlap

- Live Junction: starts collapsed (a click there opens it, but is not saved, and the other pages
  keep their own remembered state). Its pill is `position: absolute` just under the header,
  right-aligned with the content, so it scrolls away instead of floating over the feeds; at
  390 px it sits beside the "Live Junction" heading.
- Elsewhere: 300 px wide (charts redrawn for that width: label column 70, value column 110,
  so nothing is clipped; slide min-height 404 px = the tallest slide, so it does not jump).
- **Added beyond the brief**: from 1200 px up, an open panel reserves a right-hand gutter
  (`padding-right` on `.page`), because at 1440×900 a 300 px panel still covered "Longest red
  117 s" on the dashboard and the Round robin card on Control. Bottom space stays as before.
- Fixed on the way: `.assumed-pill` never wrapped (`.pill`'s `nowrap` came later in the CSS);
  in the narrower Round robin card it overflowed. Now `.pill.assumed-pill`.
- The backdrop text backing no longer applies inside cards (`:not(.card *)`).

### Finishing the round

- Fixed on the way: at 390 px the Live Junction page scrolled sideways by 110 px. The SUMO
  reference table's `.table-scroll` wrapper only gets its `overflow` from dashboard.css, which
  loads with the (lazy) dashboard; junction.css now gives it `overflow-x: auto` too.
- Checks: `npm run build` and `npm run lint` clean; bridge tests 20 passed; convert run twice →
  all six files byte-identical, and identical to the committed `public/data/nodes/J1/`; PPO repo
  `git status --porcelain` empty; no banned words in the UI, data or READMEs.
- Headless Chrome over CDP (the checks from earlier rounds were not in the repo, so they were
  rewritten): **92/92** — every page at 1440×900 and 390×844 (renders, no console errors, no
  sideways page scroll, no banned words, one backdrop on node pages / none on Network), backdrop
  properties, the J1 tag (href, keyboard Tab + Enter) and beacon click opening Live Junction,
  planned beacons → empty state, dashed links + labels, "Illustrative map", phone pan starting on
  J1, all three modes on Live Junction (moving, pause freezes, resume, seek rebuilds at the new
  time, pill clear of the junction), panel width / no overlap while scrolling on Control,
  Dashboard and Network, persistence across reload and in-app navigation, collapse on Live
  Junction and in LQF, bottom sheet at 390 px, reduced motion.
- Traffic, final build, 30 s per mode: 0 overlaps, 0 entries on red, 0 vehicles removed in view;
  same seed twice → identical, seed 7 → different.
- fps (final build): ~40 vehicles, no videos: 60.0 with and without the backdrop (4 runs);
  1440×900 data-driven: 59.9 (t=500) and 52.2 (t=170, videos decoding after a seek; the same
  scenario read 59.9 earlier); 390×844: 59.7. With the three videos at 2400 px: ~30, limited by
  headless software video decoding (unchanged with the traffic layer hidden).

## 2026-10-19: UI v2 round 4 (branch feat/ui-v2, worked unattended)

### Part 1: per-arm charts as bars only

- Trend lines removed from "Vehicles in view per arm" and "Queue estimate per arm"; grouped bars
  per arm per bin, growing with playback as before (bin selector and "Show whole clip" unchanged).
- Arms keep their colours, and the bars now carry the secondary encoding the dashed lines used
  to: West solid, East diagonal hatch, South dots (SVG patterns; legend swatches use the same).
  The patterns live in a hidden SVG next to the chart: Recharts drops custom children inside a
  chart, so a `<defs>` component there rendered nothing (bars came out as empty outlines).
- "Up to now": a narrow panel at the right of each chart on the same y axis, one labelled bar
  per arm = mean of the 5 s series from 0:00 to the current clip time (`meanUpTo`, recomputed
  only when a new series point is reached; seeking recalculates it). As one more category among
  60 bins it would have been ~10 px wide and unlabelable, hence its own panel. Its tooltip gives
  the range and sample count. "Show whole clip" only reveals bins; "Up to now" still means up to
  the playhead.

### Part 2: J3 on the network map

- J3 added as a planned node in nodes.json (position x 1, y 1) and map.json (pin at the end of
  J1's South road; the `south-spur` main road now ends there instead of running off the map).
  The link is J1 South arm ↔ J3 **North** arm: `Arm` is West/East/South (J1's arms, used all over
  the replay code), so neighbour links got their own `LinkArm = Arm | 'north'` instead of
  widening `Arm`.
- Neighbour links are offset perpendicular to their direction (north of east-west links, east
  of north-south ones), and the label of a north-south link sits beside it, not above.
- **Fixed on the way**: last round's final tilt tweak (`top: -34%`, height 162 %) made the tilt
  box taller than the map's aspect, so the SVG's "slice" cropped the sides and J0 sat off the
  left edge of the stage (the checks then only counted the beacons, not their visibility). The
  box now uses the map's own aspect ratio (`aspect-ratio: 1200/700`) at a placement found by
  measuring the projected pins; all four junctions and every label are inside the stage at
  1440 and 390 px (phone: inside the pannable 760 px stage).

### Part 3: simulated hardware

- Read (read-only) from the PPO repo @ dfd7c5e: src/deployment/esp32_client.py, esp32_wifi_client.py,
  traffic_light_bridge.py, signal_program.py, signal_controller.py, intersection_runner.py;
  firmware/esp32_4head_traffic/*.ino; hardware/esp32_wifi_controller/*.ino; configs/intersection.yaml,
  traffic.yaml; paper.tex:357-359. Every protocol detail in docs/HARDWARE_API.md cites file:line.
- Two transports exist: USB serial to the four-head ESP32 (12-bit mask, `OK <mask>` / `REJ`, 0.2 s
  ack timeout, 15 s firmware watchdog), which is what the runner uses; and a Wi-Fi TCP two-head
  prototype (6-bit mask, port 8888, no ack, no watchdog), documented but not simulated.
- `src/hardware/protocol.ts` mirrors the encoding and validation; `sim.ts` is a clip-time state
  machine (5 s ticks, camera failure counts, fail-safe reasons named like the runner's, ESP32
  applied mask and watchdog); 12 vitest tests (`npm test`; vitest 3.2.4 added as a dev dependency).
- Faithful-to-the-code details that may surprise: after an ack timeout the Pi goes all-red at
  once in software, but the LEDs keep the last applied mask until the ESP32 watchdog fires 15 s
  after the last good frame; a policy error is all-red for one tick only (the runner re-decides
  next tick); recovery goes green at once when the all-red has already lasted 2 s.
- **Proposed** (not in the repo, marked in the log and the doc): switching the controller at run
  time (the runner fixes it at start-up) and pushing a frame on every aspect change. The runner
  pushes once per 5 s tick, so with 3 s + 2 s clearance the LEDs can skip the all-red; the page
  offers both cadences, default "on change" so the LEDs show the clearance timing as asked.
- The page's mode is local (starts from the Control page's mode); triggers never touch the
  recorded data or the global mode, and reset on reload. Replay sources gained
  `getTimelines()` so the page can follow any mode's timeline.
- Phone width: the diagram switches to a top-to-bottom layout instead of scrolling sideways.

### Part 4: "Why PPO?" panel draggable and bigger (added mid-round)

- Panel (header or grip handle) and pill drag with pointer events (mouse, pen, touch;
  `touch-action: none` on the drag surfaces), grab cursor, 6-dot handle. A press becomes a drag
  after 4 px; the click that follows a drag is swallowed, so a short tap on the pill still opens it.
- Position = distances from the right and bottom edges (the pill and the panel share the corner),
  clamped to the viewport with an 8 px edge, re-clamped after open/collapse and on resize, stored
  in `stc.whyPpo.pos` (try/catch). One position for every page.
- Reset: "⋯" menu → "Reset position", or double-click the handle. Pointer capture retargets the
  double-click to the header, so the header remembers whether the press began on the handle
  (capturing only after the drag starts lost fast drags in testing).
- Keyboard: arrows on the focused handle (or pill) move 16 px, Shift 64 px, without changing
  slides; the move help is linked with aria-describedby.
- 380 px wide, body 15 px, chart text 13 px, chart rows 25 % taller (30 → 38 px); the slides'
  min-height is the tallest slide (418 px), so all four are 531 px tall.
- Default places: the pill is bottom-right on every page (the Live Junction "top margin" pill from
  round 3 is gone); the open
  panel stays bottom-right with the right-hand gutter (now 420 px), dropped once it is moved.
  Live Junction still starts collapsed. Phones keep the bottom sheet, not draggable there.
- **Follow-ups requested during the round**:
  - The panel no longer appears on the Network page (it showed the default junction's panel
    there); it shows on a junction's own pages only.
  - Collapsing moved the pill: the pill and the panel shared a bottom-right anchor, so the pill
    landed at the panel's bottom-right corner. Now they share the **top-left** spot (the pill
    takes the panel header's place), and clamping is display-only: opening a pill parked near
    the bottom nudges the taller panel up to fit, and collapsing returns the pill to its own spot.
    Storage key changed to `stc.whyPpo.spot` (`{left, top}`); an old `stc.whyPpo.pos` is ignored.

### Finishing round 4

- `npm run build`, `npm run lint` clean; `npm test` 12/12 (hardware simulation); bridge tests 20
  passed; convert run twice → all six files byte-identical and identical to the committed data;
  PPO repo `git status --porcelain` empty; no banned words in the UI, data, README or
  docs/HARDWARE_API.md.
- Headless Chrome over CDP: **193/193** — every page (incl. Hardware, J0 and J3 empty states) at
  1440×900 and 390×844 (renders, no console errors, no sideways scroll, no banned words); J3 beacon,
  link label, card and empty state, every map label inside the stage at both widths; charts: no
  trend lines, patterned bars, 20/60 bins at 3:20, "Up to now" labels equal to the series mean
  from 0:00 (checked against ppo_timeline.json), growth while playing, recalculation after seeking
  forward and back, tooltip, fits at 390 px; Hardware page at both widths: badge, LEDs, exact
  frames and `OK` acks, North held red, yellow and all-red shown, ack loss → fail-safe + red chip
  + watchdog after 15 s + reopen attempts, restore, camera loss counted 1/3 → all-red at 3/3 →
  recovery, policy error for one tick, mode switch after the clearance (logged "proposed"), no
  effect on the Control page's mode, Control tiles link there, reload starts afresh; "Why PPO?":
  not on the Network page, pill bottom-right and clear of the header on every page at both widths,
  380 px with equal slide heights, mouse / touch / keyboard drag, clamping, persistence across
  pages and reloads, reset from the menu and by double-click, collapse keeps the spot, tap vs
  drag on the pill, resize clamping, phone bottom sheet; plus last round's checks (modes, seeking,
  reduced motion, backdrop, panel collapse rules).
- Contrast over the backdrop on the new Hardware page: minimum 6.65:1 (390 px), 7.52:1 (1440 px).
- Note: last round's rule "the Live Junction pill sits in the top margin" was replaced by this
  round's request (pill bottom-right by default on every page), so on Live Junction the collapsed
  pill can now sit over the lower part of the page while scrolling, like on the other pages.
