# Smart Traffic UI

Frontend for the Smart Traffic patent demo: a network of junctions, of which one is live today — J1, a Chennai T-junction (West, East, South arms) — whose signals are driven by one of three controllers: a PPO model fed by YOLO detections from three cameras, Longest Queue First (the arm with the longest queue gets green), or a fixed round-robin cycle.

Stack: React 19 · Vite 6 · TypeScript · React Router · Recharts.

| Route                  | Page          | What it shows                                                                                     |
| ---------------------- | ------------- | ------------------------------------------------------------------------------------------------- |
| `/`                    | Network       | Tilted city map with the junctions: J1 live; J0, J2 and J3 planned; the entry page                 |
| `/node/:id/control`    | Control       | PPO model / Longest Queue First / Round robin selector, device and fail-safe status, mode history   |
| `/node/:id/live`       | Live Junction | Animated T-junction, three synced camera feeds, current decision (and why LQF chose it), scrub bar  |
| `/node/:id/dashboard`  | Dashboard     | Observed results for the selected mode, per-arm charts that grow with playback, SUMO results       |
| `/node/:id/hardware`   | Hardware      | Simulated Raspberry Pi → ESP32 → signal heads: LEDs, message log, fault triggers and fail-safe      |

The v1 routes `/junction` and `/dashboard` redirect to J1 (`nodes.json` → `defaultNode`).

![Network](docs/screenshots/network.png)
![Control](docs/screenshots/control.png)
![Live Junction](docs/screenshots/junction.png)
![Dashboard](docs/screenshots/dashboard.png)

## Run it

**Live (the default):** one command starts the model on the three clips and serves the UI:

```powershell
powershell -ExecutionPolicy Bypass -File bridge\run_live.ps1      # Windows
bridge/run_live.sh                                                # bash
```

Then open <http://127.0.0.1:8000/>. See [Running live](#running-live) below.

**Frontend only:**

```bash
npm install
npm run dev        # http://localhost:5173/Smart-Traffic-UI/ (proxies /api and /ws to :8000)
npm run build      # type-check + production build into dist/
npm run lint
npm run preview    # serve dist/ (videos are served here too)
```

Node 20+ is required (Node 23.6+ if you want to run the timeline generator script directly).

## Camera videos

Drop the three 10-minute clips into the `videos/` folder at the repo root with exactly these names:

```
videos/approach_west.mp4
videos/approach_east.mp4
videos/approach_south.mp4
```

- The dev and preview servers serve that folder at `/Smart-Traffic-UI/videos/` (with range requests, so seeking works).
- The clips are ~125 MB each, over GitHub's 100 MB file limit, so `videos/` is **git-ignored** and the files are never copied into `dist/`.
- A missing file shows a dark "Video feed" placeholder instead of the video.
- To host the clips elsewhere (CDN, the Pi, …) set `VITE_VIDEO_BASE_URL`, e.g. `VITE_VIDEO_BASE_URL=https://example.com/clips/`.

All three videos, the decision timeline, the traffic animation, the network map and the dashboard charts follow one shared clip clock (`src/data/clock.ts`); play/pause and the scrub bars drive all of them together. With recorded data the clock takes its length from `run_info.json` (`clipS`).

### Live Junction traffic animation

`src/components/junction/` draws the traffic on **one SVG layer** over the three arms and the
junction box (`TrafficLayer.tsx`), driven by `traffic.ts`:

- **Vehicles**: car, auto-rickshaw, bike, scooter, city bus (red/cream, no text) and lorry, top
  view at realistic relative sizes, speeds and acceleration (`vehicles.ts`). Mix weights in
  `src/config/ui.ts` → `traffic.mix` (car 40, bike 20, scooter 15, auto 12, bus 7, lorry 6).
  Following distance and stopping use each vehicle's own length.
- **Movements**: every incoming vehicle picks a movement when it spawns (keep-left T-junction):
  West straight → East or right → South; East straight → West or left → South; South left → West or
  right → East. It drives through the box on a Bezier path (tight for left turns, wide for right),
  rotating along the tangent, into the destination's exit lane and off-screen: one vehicle from
  start to finish, no fading. Exit lanes only receive vehicles from the junction.
- **Who may enter the box**: a movement may cross the stop line only while its origin arm is
  green. The green arms come from the data (each decision's `arms`, from the phase → green-arms
  mapping in the replay's `topology.phase_green_arms`):

  | Phase (or cycle step) | Green arms | Allowed movements |
  |---|---|---|
  | NS-through | South | South left → West, South right → East |
  | NS-protected | South | South left → West, South right → East |
  | EW-through | West + East | West straight → East, West right → South, East straight → West, East left → South |
  | EW-protected | West | West straight → East, West right → South |
  | Round robin: West / East / South step | that arm | that arm's movements |

  A vehicle also waits at the line while a vehicle already in the box has a path that crosses or
  merges with its own (in EW-through: West right × East straight, West right × East left). One
  kept waiting at a green for 3 s gets its turn: conflicting approaches hold back until it goes.
  On yellow, vehicles close to the line carry on and the rest stop smoothly; on red they queue
  with brake lights on.
- **Data vs look**: queue lengths (series `queue`, growing while red) and vehicles in view
  (series `vehicles`) follow the recorded data. Only the look is random: spawn gaps, cruise speed
  (±15 %), vehicle type, turn choice and a slight offset within the lane.
- **Seeded**: randomness comes from mulberry32 (`rng.ts`), seeded from `traffic.seed` (42) mixed
  with the clip time of each seek, and the simulation steps in fixed 1/60 s increments of clip
  time, so the same seed gives the same animation. `?seed=N` overrides the seed; `?debug` shows
  the seed, vehicle count, fps and a "Reshuffle traffic" button.

## Data layer

Components never fetch data themselves; everything goes through the `DataSource` interface in `src/data/types.ts`:

```ts
interface DataSource {
  getMode(): Promise<Mode>
  setMode(m: Mode): Promise<Mode>          // resolves once the controller confirms
  getStatus(): Promise<DeviceStatus>
  getModeHistory(): Promise<ModeChange[]>
  subscribeDecisions(cb: (d: Decision) => void): () => void
  decisionAt?(t: number): Decision | null  // replay sources: the decision at any clip time
  getMetrics(range: 'clip' | 'session'): Promise<Metrics>
  getEvidence(): Promise<Evidence | null>  // recorded-run provenance + results (static source only)
}
```

`VITE_DATA_SOURCE` picks the source: `api` (default), `static` or `mock`.

- **api**: the live backend (`bridge/server/`, see [Running live](#running-live)). The model runs
  on the clips in real time and each decision arrives over `/ws/decisions`; the clock follows the
  server's clip time (the readout shows LIVE, or PAUSED). The pause button pauses the backend's
  model loop itself, so the feeds, decisions and signal countdowns freeze together; seek and scrub
  are disabled. The dashboard is
  the same evidence dashboard, fed live: observed metrics and per-arm series for the current clip
  loop, each mode counting the time it was running. Model provenance, the SUMO results and the
  round-robin cycle still come from the static evidence JSON in `public/data/nodes/<id>/`
  (bundled into `dist/`). If the backend cannot be reached the page shows "Backend offline: start
  it with bridge/run_live.ps1" and keeps reconnecting (1 s, doubling to 30 s).

- **static**: replays the recorded runs produced by the Python bridge (`bridge/`, see
  [bridge/README.md](bridge/README.md)) from `public/data/nodes/<id>/*.json`. The Control selector
  picks the PPO, LQF or round-robin timeline; device status is a placeholder and the fail-safe
  reads "n/a (recorded replay, no device)". The dashboard shows "Observed on Chennai footage" (for
  the selected mode) and "Simulation (SUMO)" separately, and the model line names the checkpoint
  the PPO repo's deployment manifest chose (`run_info.json` → `modelDisplay`). A "Provisional —
  old-reward model" badge appears only while `run_info.json` says `provisional: true`. LQF is
  offered only when its replay exists (`run_info.json` → `modes.lqf`); it is never invented. To
  regenerate the data see [bridge/README.md → How to reproduce](bridge/README.md#how-to-reproduce).
- **mock**: the deterministic simulator below (sample numbers; it has PPO, LQF and round-robin
  timelines, and its metrics compare PPO with round robin only).

### Modes

`Mode = 'ppo' | 'lqf' | 'round_robin'`. The selection is per junction and remembered in
`localStorage` (`stc.mode.<source>.<node>`, best effort: blocked storage just falls back to PPO).
Every option's one-line description comes from the data: the PPO and LQF intervals from
`run_info.json`, the round-robin timing from `round_robin_timeline.json` → `cycle`.

### "Why PPO?" panel

A floating explainer (`src/components/WhyPpoPanel.tsx`), rendered once outside the routes so it
stays put while a junction's pages change (it is not shown on the Network page): bottom-right on
desktop (380 px wide; from 1200 px up the pages keep a right-hand gutter for it while it sits there), a bottom sheet on phones. On Live Junction it
starts collapsed to its pill. The panel (by its header or the grip handle) and the pill can be
dragged anywhere in the viewport with mouse, pen or touch; a short tap on the pill still opens it.
With the handle focused, the arrow keys move it by 16 px (Shift: 64 px). The pill and the panel
share one top-left position, so collapsing leaves the pill where the panel was and opening puts
the panel where the pill was. It is drawn inside the viewport (also on resize) without changing
the remembered spot, kept across pages and reloads (`stc.whyPpo.spot`), and reset
from the panel's "⋯" menu or by double-clicking the handle. Phones keep the fixed bottom sheet. Four slides
(throughput, stranded vehicles, switching, bottom line) with prev/next, dots and arrow keys; it is
open while PPO is selected and collapses to a "Why PPO?" pill in LQF and round-robin modes (the
open/closed choice is remembered). Every number and sentence comes from
`simulation_metrics.json` → `whyPpo`, generated by `bridge/convert.py` from the PPO repo at the
pinned commit and cited as `file:line`; values the PPO repo does not have (fixed-time switching,
fixed-time ground truth) are left out. With the mock or API source there is no cited data, so
the panel is not shown.

### Nodes and the network page

`public/data/nodes.json` describes the network: for each junction its `id`, `name`, `status`
(`live` / `planned`), grid `position`, `arms`, `dataDir` and `neighbours` (which of its arms leads to
which neighbour, and the neighbour's arm at the other end). The map, the node cards and the
`/node/:id/*` routes are all generated from it. Planned nodes have no `dataDir`; the UI shows them
greyed with "Planned — not deployed" and an empty state, never traffic. The links between neighbours
are labelled "Neighbour data sharing — design only (paper §7), not implemented".

**The city map** (`public/data/map.json`, drawn by `src/components/city/`) is illustrative
original artwork, not a real map: a "holographic" city with a dark green-black base, dense thin
streets with irregular blocks, a river, 3–5 glowing main roads and ~1,500 warm city lights. The
river, main roads and junction pins are listed in the file; the streets and lights are generated
from the `streets` / `lights` seeds there (same file → same city). J1 sits on the east-west main
road as a T-junction (thin streets keep clear of it). One renderer (`HoloCityMap`) draws it in
two places:

- **Network page**: tilted in 3D (`rotateX(50deg) rotateZ(-8deg)`) with fog at the top and bottom,
  a pulsing amber beacon at J1 with the "Current intersection · J1" tag on a leader line (the tag,
  a keyboard-focusable link, and the beacon both open J1's Live Junction), grey beacons at J0, J2
  and J3 ("Planned — not deployed", same empty-state panel), the dashed "design only (paper §7)"
  neighbour links and slow light pulses along the main roads (off under reduced motion). At phone
  width it pans inside its card and starts on J1.
- **Control, Live Junction and Dashboard**: the same tilted city as one fixed, static layer behind
  the content (`CityBackdrop`: aria-hidden, no pointer events, opacity 0.48, fog, 0.6 px blur).
  Cards stay opaque; headings and notes that sit straight on it get a dark backing so text keeps
  ≥ 4.5:1 contrast.

**Adding a junction** needs a config entry and a data folder, no code:

1. Add the node to `public/data/nodes.json` (`status: "live"`, `dataDir: "nodes/<id>/"`, its
   `position`, `arms` and `neighbours`; add the reverse neighbour entry on the node it connects to).
2. Produce its data: set `node_id: <id>` in `bridge/config/bridge.yaml` (with that junction's clips
   and calibration), run `bridge/run_all.ps1` (or `.sh`), and commit `public/data/nodes/<id>/`.

UI defaults (chart bins 10 s, offered 5 / 10 / 30 s; the nodes file; the storage key) live in
`src/config/ui.ts`; the LQF re-check interval (30 s) is `lqf_interval_s` in `bridge/config/bridge.yaml`.

A `Decision` is a green segment: `arms: Arm[]` can hold two arms (the EW-through phase greens West
and East together), and `yellowS` / `allRedS` give its clearance.

```
src/data/
  types.ts              Mode, Arm, Signal, Decision, DeviceStatus, Metrics, DataSource
  index.ts              picks the source from VITE_DATA_SOURCE, owns the shared clock
  signals.ts            signal rules: green → 3 s yellow → 2 s all-red; one or more arms green
  clock.ts              shared 10-minute clip clock
  hooks.ts              React hooks (useMode, useStatus, useDecision, useMetrics, useEvidence, useClock)
  nodes.ts              nodes.json loader, links between neighbours
  NodeProvider.tsx      scopes a view to one live node: its data source and selected mode
  modeText.ts           mode descriptions and the round-robin cycle text, from the data
  bins.ts               groups the 5 s series into chart bins
  static/
    StaticDataSource.ts recorded runs in public/data/nodes/<id>/ (VITE_DATA_SOURCE=static)
  mock/
    MockDataSource.ts   simulated sample data (VITE_DATA_SOURCE=mock)
    ppo_timeline.json   ~10-min PPO decision timeline (generated)
    sim.ts              deterministic queue simulator behind all mock numbers
  api/
    ApiDataSource.ts    the default source: the live backend (REST + /ws/decisions, reconnecting)
    guards.ts           runtime checks of backend JSON against types.ts
    contract.test.ts    checks a recorded server sample (written by bridge/tests/test_server.py)
```

The KPI tiles on the dashboard come from one config array, `src/config/metrics.ts`. Add, remove or reorder entries there.

To regenerate the PPO timeline after changing the simulator: `node scripts/gen-ppo-timeline.ts`.

## Running live

`bridge/run_live.ps1` (or `run_live.sh`) builds the UI if `dist/` is missing or older than `src/`,
checks `engine/` against `engine/ENGINE_SOURCE.md`, and starts the backend
(`bridge/server/run.py`, FastAPI + uvicorn) on `http://127.0.0.1:8000/`. Options:
`-Mode ppo|lqf|round_robin` (mode at start-up), `-Port`, `-HostName`, `-NoBuild`
(`run_live.sh [mode] [port]`, `NO_BUILD=1`). Ctrl+C stops it. Needs the bridge venv
(`bridge/requirements.txt`), the normalised clips (`bridge/scripts/prepare_media.py`) and, for the
feeds, the clips in `videos/`. Everything runs locally on the CPU; there is no hardware: the
signals exist only in the UI.

What runs: a background loop plays the three clips on the wall clock through `engine/`'s
perception and controllers (YOLO26n → StateExtractor → PPO + safety governor, or LQF, or round
robin → SignalProgram), decides every 30 s of clip time and loops at the end of the clip. When
perception falls behind real time, frames are dropped (about 3 of the 6 observations a second
survive on this laptop); decisions stay on the 30 s cadence. Switching mode on the Control page
always clears: 3 s yellow, 2 s all-red, then the new controller's green; the request returns
once that is done. The full trace goes to `bridge/out/live_<timestamp>/trace.jsonl`.

The backend serves the built UI, its data, the clips and the API from one origin:

- `GET /api/mode` → `{ mode }`; `POST /api/mode` `{ mode }` → `{ mode }` after the clearance
- `GET /api/modes` → `{ ppo, lqf, round_robin }`
- `GET /api/status` → `DeviceStatus` (no device: ESP32 not linked, fail-safe not applicable)
- `GET /api/mode/history` → `ModeChange[]`
- `GET /api/metrics?range=clip|session` → `Metrics` (convert.py's definitions; `avgWaitS` and
  `throughputPerH` are `null`: open-loop footage has no causal wait or throughput)
- `POST /api/pause`, `POST /api/resume` → hold / release the model loop (clip time, perception,
  decisions and the signal's timers stop; the signal keeps its current aspects). They return the
  `/api/live` state once the loop has stopped or restarted; a resume carries on from the same frame
  (the paused time is not caught up). A mode switch is refused (409) while paused.
- `GET /api/live` → clip time, loop, paused, decisions in the last 2 min, dropped frames, latency, errors
- `GET /api/live/evidence` → live `ObservedMetrics` and series for the dashboard
- WebSocket `/ws/decisions` → `hello`, then one `Decision` per message (a segment is sent again
  when it is extended or closed); `clock`, `mode`, `series`, `loop` and `paused` messages carry a `type`

The junction animation stays smooth whatever the network does: live, the clock never jumps for
gaps under 5 s (it runs up to 10 % fast or slow to close them), a new, late, repeated or wrong
decision only changes the signals from that moment on, and the road is built once and never
cleared (re-syncs, reconnects, backend restarts, loop wraps and pauses leave every vehicle where
it is). Vehicles are drawn between simulation steps, so each frame moves them by exactly the
frame's time.

**Stress test (dev only):** run a backend with a short loop,
`bridge\.venv\Scripts\python bridge\serverun.py --port 8010 --clip-s 75`, then
`LIVE_BACKEND=127.0.0.1:8010 npm run dev` and open `/node/J1/live?stress&debug`. Every decision then
arrives 3 s late, twice, after a stale copy and sometimes after a wrong one, and the socket drops
every 35 s; `--clip-s` makes the clips wrap every 75 s. `?debug` exposes the traffic engine and the
clock (`window.__traffic`, `window.__clock`) for checks. Neither option exists in a build.

During development run the backend with `-NoBuild` and `npm run dev` beside it (Vite proxies
`/api` and `/ws` to port 8000, or to `LIVE_BACKEND`). `VITE_DATA_SOURCE=static` replays the recorded runs without a
backend; `VITE_API_BASE_URL` (or a node's `apiBaseUrl` in `nodes.json`) points the UI at another host.

### Updating the model when Santhosh updates his repo

The model code and weights live in `engine/smart_traffic_ppo/`: a byte-for-byte copy of only the
files the pipeline uses (48 files, 12.6 MB) from his PPO repo, listed with their SHA-256 in
`engine/ENGINE_SOURCE.md`. His repo is not used at run time.

1. In his repo, commit (or check out) the version to take; `git status` must be clean.
2. `cd bridge; .venv\Scripts\python scripts\sync_engine.py` copies the same file list again and
   rewrites `engine/ENGINE_SOURCE.md` (source, branch, commit, date, hashes). It refuses on a
   dirty repo. If the deployed model changed, add its checkpoint to `FILES` in `sync_engine.py`
   (the list is the set `run_replay.py` opens; new imports need adding there too).
3. Set `ppo_commit` in `bridge/config/bridge.yaml` to the same commit.
4. Check it: `.venv\Scripts\python runner\run_replay.py --mode ppo --max-seconds 120`, then
   `run_all.ps1` + `convert.py` to regenerate `public/data/` from the new model (see
   [bridge/README.md](bridge/README.md)).
5. Commit `engine/`, `ENGINE_SOURCE.md` and `bridge.yaml` together. `engine/** -text` in
   `.gitattributes` keeps the bytes (and so the hashes) unchanged on every checkout.

## Deploying to GitHub Pages

`npm run deploy` builds and publishes `dist/` to the `gh-pages` branch. The build copies `index.html` to `404.html` so deep links like `/node/J1/live` work. The videos are not deployed (see above), so feeds show the placeholder unless `VITE_VIDEO_BASE_URL` points somewhere public.

### Hardware page (simulated)

`/node/:id/hardware` (header link "Hardware"; the Control page's device and fail-safe tiles link
to it) shows what the Raspberry Pi edge runner and the four-head ESP32 controller would do while
replaying the selected run. The diagram (cameras → Pi → ESP32 → signal heads) animates as frames
and acks flow, the LEDs show the ESP32's applied mask, and a log lists every serial frame exactly as
the Pi writes it (`2145
`) with the simulated reply (`OK 2145`), in clip time. Triggers simulate
an ESP32 that stops acknowledging, a lost camera, a policy/validation error, a mode switch and
recovery. They follow the PPO repo's rules (0.2 s ack timeout, 3 failed camera ticks, 15 s ESP32
watchdog, 3 s yellow + 2 s all-red), change only this page's simulation and reset on reload. The
state machine is `src/hardware/sim.ts` (the protocol constants are in `protocol.ts`, the tests in
`sim.test.ts`, run with `npm test`); a real Pi client can replace it behind the same interface.
The contract, with sources, is in [docs/HARDWARE_API.md](docs/HARDWARE_API.md).

## Other docs

- [docs/HARDWARE_API.md](docs/HARDWARE_API.md): UI ↔ Pi ↔ ESP32 contract (serial protocol from the PPO repo, proposed HTTP/WebSocket endpoints, sequence diagrams)
- [SYSTEM_ANALYSIS.md](SYSTEM_ANALYSIS.md): analysis of the Smart-Traffic-PPO system
- [INTEGRATION_GUIDE.md](INTEGRATION_GUIDE.md): hardware/gateway notes (written for the previous UI)
