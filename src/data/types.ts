/** PPO model, Longest Queue First, or the assumed fixed round-robin cycle. */
export type Mode = 'ppo' | 'lqf' | 'round_robin'
export const MODES: readonly Mode[] = ['ppo', 'lqf', 'round_robin']
export type Arm = 'west' | 'east' | 'south'
export type Signal = 'green' | 'yellow' | 'red'

/**
 * A green segment: `arms` are green for `durationS` from clip time `t`, then show
 * yellow for `yellowS` and all-red for `allRedS` before the next segment.
 * Several arms can be green together (e.g. the EW-through phase greens West and East).
 */
export interface Decision {
  /** Clip seconds at which the green starts. */
  t: number
  arms: Arm[]
  signal: Signal
  durationS: number
  /** Defaults to 3 s. 0 when the segment runs to the end of the clip. */
  yellowS?: number
  /** Defaults to 2 s. */
  allRedS?: number
  queue: Record<Arm, number>
  vehicles: Record<Arm, number>
  /** Clip seconds of the decision that started this green (earlier than `t` by the clearance). */
  decisionT?: number | null
  /** Later decisions that kept this green running (same phase chosen again). */
  extendedAt?: number[]
  /** Policy phase name, e.g. `EW-through`. */
  phase?: string
  proposedPhase?: string
  override?: boolean
  overrideRule?: string | null
  /** Green time the model asked for. Logged only: timing follows the fixed decision cadence. */
  requestedDurationS?: number
  /** LQF only: the arm whose queue was longest at the decision, and the queues compared. */
  winnerArm?: Arm
  lqfQueues?: Record<Arm, number>
  tieRule?: string
  source?: string
}

export interface FailsafeStatus {
  /** True while the controller holds every arm at red. */
  active: boolean
  /** False when there is no device to fail safe (recorded replay). */
  applicable: boolean
  reason: string | null
}

export interface DeviceStatus {
  piOnline: boolean
  ip?: string
  esp32: boolean
  cameras: number
  /** e.g. "3 cameras + 1 empty input (T-junction)", when the source knows it. */
  camerasLabel?: string
  lastSwitch?: { at: string; from: Mode; to: Mode }
  /** True when no device is connected and these values are stand-ins. */
  placeholder?: boolean
  failsafe?: FailsafeStatus
}

export interface ModeChange {
  at: string
  /** Absent for the boot entry. */
  from?: Mode
  to: Mode
  source: string
}

export type MetricsRange = 'clip' | 'session'

/** `null` where the source has no definition (live replay: open-loop footage has no causal wait or throughput). */
export interface ArmSummary {
  throughputPerH: number | null
  avgWaitS: number | null
  /** Fractions of the range spent in each signal state; sum to 1. */
  share: Record<Signal, number>
}

export interface ControllerSummary {
  avgWaitS: number | null
  avgQueue: number
  throughputPerH: number | null
  switchesPerH: number
  vehiclesDetected: number
  perArm: Record<Arm, ArmSummary>
}

export interface Metrics {
  range: MetricsRange
  horizonS: number
  ppo: ControllerSummary
  roundRobin: ControllerSummary
  /** Total vehicles queued across all arms, sampled over the range (null while that controller was not running). */
  queueSeries: { t: number; ppo: number | null; roundRobin: number | null }[]
  /** Each controller's decisions in the range, oldest first. */
  decisions: { ppo: Decision[]; roundRobin: Decision[] }
}

/** public/data/nodes/<id>/run_info.json, written by bridge/convert.py. */
export interface RunInfo {
  generatedAt: string
  modelFile: string
  /** e.g. "ppo_rush_hour_mlp_aligned_rand_101_final (aligned reward, deployment manifest)" */
  modelDisplay: string
  modelSha256: string
  rewardLabel: 'ALIGNED' | 'ALIGNED (high-demand)' | 'OLD'
  rewardFile: string | null
  provisional: boolean
  provisionalLabel: string | null
  deployment: {
    manifest: string
    manifestSha256: string
    manifestUpdated: string | null
    scenario: string
    scenarioSource: string
    defaultScenario: string
    checkpointFromManifest: boolean
  } | null
  ppoCommit: string
  bridgeCommit: string | null
  bridgeDirtyAtRun: boolean | null
  converterSha256: string
  configSha256: Record<string, string> | null
  seeds: { seed: number | null; seeded: string[] | null; torchThreads: number | null; policyAction: string | null }
  overrides: { field: string; stored: unknown; used: unknown }[]
  /** "Manifest: phase-end decisions; this replay uses a fixed 30 s interval." */
  cadenceNote: string | null
  cameras: { inputs: number; cameras: Arm[]; emptyInputs: string[]; label: string }
  packageVersions: Record<string, string | null>
  node: string | null
  /** Which modes have a recorded run (LQF is false until its replay exists). */
  modes: Record<Mode, boolean>
  calibration: string
  signalTimingLabel: string
  decisionIntervalS: number
  lqfIntervalS: number | null
  clipS: number
  runs: { ppo: string; roundRobin: string; lqf: string | null }
  processedS: { ppo: number; roundRobin: number; lqf: number | null }
  lqfBridgeCommit: string | null
  governor: string
  legalMask: string
  untrainedInputs: string
  deviceStatus: string
  failsafe: string
}

/** The assumed round-robin cycle, as written by the bridge (round_robin_timeline.json). */
export interface RoundRobinCycle {
  order: Arm[]
  greenS: number
  yellowS: number
  allRedS: number
  cycleS: number
  label: string
  source: string
}

export interface LongestRed {
  s: number
  from: number | null
  to: number | null
  /** The spell touches the start or end of the clip, so it may be longer in reality. */
  censored: boolean
}

export interface ObservedController {
  run: string
  durationS: number
  decisions: number
  switches: number
  switchesPerH: number
  share: Record<Arm, Record<Signal, number>>
  /** Longest unbroken red per arm over the clip. */
  longestRed: Record<Arm, LongestRed>
  latencyMs: { mean: number; p50: number; p95: number; max: number } | null
  // PPO only
  provisional?: boolean
  rewardLabel?: string
  extensions?: number
  governorOverrides?: number
  governorActionChanged?: number
  governorRules?: Record<string, number>
  durationRequestsS?: Record<string, number>
  proposedPhases?: Record<string, number>
  governedPhases?: Record<string, number>
  decisionLog?: {
    t: number
    proposed: string
    governed: string
    greenArms: Arm[]
    switch: boolean
    override: boolean
    rule: string | null
    requestedDurationS: number
  }[]
  // Round robin only
  signalTiming?: string
  cycle?: RoundRobinCycle
}

/** LQF's observed block: the same counts plus why each arm won. */
export interface ObservedLqf extends Omit<ObservedController, 'decisionLog'> {
  intervalS: number
  caveat: string
  phases: Record<string, number>
  winnerArms: Partial<Record<Arm, number>>
  ties: number
  repoLqfAgrees: number
  decisionLog: {
    t: number
    phase: string
    greenArms: Arm[]
    winnerArm: Arm
    queues: Record<Arm, number>
    switch: boolean
    tieRule: string
    repoLqfPhase: string
  }[]
}

/** public/data/nodes/<id>/observed_metrics.json: real outputs of the replay runs. */
export interface ObservedMetrics {
  label: string
  note: string
  generatedAt: string
  clipS: number
  calibration: string
  openLoop: boolean
  perception: Record<Arm, { meanInView: number; maxInView: number; uniqueTracks: number | null; meanQueueApprox: number }>
  ppo: ObservedController
  roundRobin: ObservedController
  /** Null until a full LQF replay exists. */
  lqf: ObservedLqf | null
}

/** Mean with a 95% bootstrap CI (lo/hi null when the source gives none). */
export interface Ci {
  mean: number
  lo: number | null
  hi: number | null
}

interface ScenarioReward {
  rewardFile: string | null
  highDemand: boolean
  rewardLabel: string
}

interface GroundTruthArm {
  halted: Ci
  waitingToEnter: Ci
  timeLossS: Ci
  arrived: Ci
  stranded: Ci
}

/** public/data/nodes/<id>/simulation_metrics.json: SUMO results copied from the PPO repo, every row cited. */
export interface SimulationMetrics {
  label: string
  note: string
  refinedNote: string
  /** "Governor off in the SUMO benchmark; on in the replay." */
  governorNote: { text: string; source: string } | null
  protocol: {
    evalSeeds: string
    evalSeedCount: number
    steps: number
    trainSeeds: number[]
    trainSeedCount: number
    source: string
  }
  ppoRepoCommit: string
  deployedScenario: string
  claims: { text: string; source: string }[]
  rushHour: {
    title: string
    throughputMatchesLqf: boolean
    rows: {
      controller: string
      queue: number
      wait: number
      throughput: number
      throughputCi: [number, number] | null
      emergencyWait: number
      source: string
    }[]
  }
  retrain: {
    title: string
    rows: (ScenarioReward & {
      scenario: string
      decision: string
      throughputOld: number | null
      throughputNew: number
      throughputOldCi: [number, number] | null
      throughputNewCi: [number, number]
      queueOld: number | null
      queueNew: number
      waitOld: number | null
      waitNew: number
      paired: Record<string, { change: number; ci: [number, number]; verdict: string | null }>
      source: string
    })[]
  }
  crossScenario: {
    title: string
    model: string
    note: string
    rows: {
      playedOn: string
      ppoThroughput: number
      lqfThroughput: number
      throughputResult: string
      ppoQueueT: number
      lqfQueueT: number
      shorterQueueT: boolean
      source: string
    }[]
  }
  groundTruth: {
    title: string
    rule: string
    ppoBetterIn: string[]
    mixedIn: string[]
    rows: (ScenarioReward & {
      scenario: string
      ppo: GroundTruthArm
      lqf: GroundTruthArm
      old: GroundTruthArm | null
      fewerHalted: boolean
      lessTimeLost: boolean
      fewerHaltedPlusWaiting: boolean
      ppoBetter: boolean
      source: string
    })[]
  }
  /** The "Why PPO?" panel: four short slides, every value cited as file:line @ commit. */
  whyPpo: WhyPpo
  /** Live Junction reference card: paper Table 8 values per scenario, with CIs and citations. */
  scenarioReference: ScenarioReference
  sources: string[]
}

export type RefColumn = 'halted' | 'entering' | 'lossS' | 'done' | 'stranded' | 'strandedLossS'

export interface ScenarioReference {
  /** The deployed model's scenario. */
  default: string
  columns: { key: RefColumn; label: string; better: 'lower' | 'higher' }[]
  scenarios: {
    scenario: string
    label: string
    rows: { key: 'lqf' | 'ppo' | 'ppoOld'; label: string; values: Record<RefColumn, Ci>; source: string }[]
    /** Row key to bold per column (best mean with a 95% CI clear of the others), or null. */
    best: Record<RefColumn, string | null>
  }[]
  rule: string
  source: string
}

export interface WhyBar {
  key: 'ppo' | 'lqf' | 'fixed'
  label: string
  value: number
  /** 95% CI where the source gives one; null draws no whisker. */
  ci?: [number, number] | null
  greenRunS?: number
  source: string
}

export interface WhyPpo {
  commit: string
  slides: [
    { id: 'throughput'; title: string; unit: string; bars: WhyBar[]; sentence: string },
    {
      id: 'stranded'
      title: string
      unit: string
      groups: {
        scenario: string
        highDemand: boolean
        ppoBetter: boolean
        ppo: { value: number; ci: [number, number]; source: string }
        lqf: { value: number; ci: [number, number]; source: string }
      }[]
      sentence: string
      sources: string[]
    },
    { id: 'switching'; title: string; unit: string; bars: WhyBar[]; sentence: string; sources: string[] },
    { id: 'bottom'; title: string; bullets: string[]; footnote: string },
  ]
}

export interface SeriesPoint {
  t: number
  queue: Record<Arm, number>
  queueNormalised: Record<Arm, number>
  vehicles: Record<Arm, number>
}

/** Everything the static (recorded-run) data source can show beyond the mock's metrics. */
export interface Evidence {
  runInfo: RunInfo
  observed: ObservedMetrics
  /** Saved SUMO results: recorded replay only. The live backend sends none (everything shown is computed live). */
  simulation: SimulationMetrics | null
  /** 5 s series per mode; a mode without a run has none. */
  series: Partial<Record<Mode, SeriesPoint[]>>
  cycle: RoundRobinCycle
}

export interface DataSource {
  getMode(): Promise<Mode>
  /** Resolves with the confirmed mode once the controller has applied it. */
  setMode(m: Mode): Promise<Mode>
  getStatus(): Promise<DeviceStatus>
  getModeHistory(): Promise<ModeChange[]>
  /** Calls `cb` with the decision in force now, then again on every new decision. */
  subscribeDecisions(cb: (d: Decision) => void): () => void
  /**
   * The decision in force at clip time `t`, read synchronously (null until loaded). Replay
   * sources only: lets the junction animation step through clip time reproducibly.
   */
  decisionAt?(t: number): Decision | null
  /** Every mode's decision timeline (replay sources only; the Hardware page simulates any mode). */
  getTimelines?(): Promise<Partial<Record<Mode, Decision[]>>>
  getMetrics(range: MetricsRange): Promise<Metrics>
  /** Recorded-run provenance and results; null for sources without them (mock, api). */
  getEvidence(): Promise<Evidence | null>
  /** Calls `cb` whenever the mode changes (from any view); returns an unsubscribe. */
  onModeChange(cb: (m: Mode) => void): () => void
  /** Modes this source can run; a recorded source without an LQF run reports lqf: false. */
  getAvailableModes(): Promise<Record<Mode, boolean>>
  /** True for the live backend: the clock follows the server and cannot be paused or seeked. */
  readonly live?: boolean
  /** Live sources: how often evidence (observed metrics, series) should be re-fetched. */
  readonly evidencePollMs?: number
}
