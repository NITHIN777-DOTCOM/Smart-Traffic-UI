import type { ClipClock } from '../clock'
import { loadMode, saveMode } from '../modeStorage'
import { decisionAt } from '../signals'
import type {
  DataSource,
  Decision,
  DeviceStatus,
  Evidence,
  Metrics,
  Mode,
  ModeChange,
  ObservedMetrics,
  RoundRobinCycle,
  RunInfo,
  SeriesPoint,
  SimulationMetrics,
} from '../types'

/**
 * Recorded-run backend for one node: replays the bridge's output in
 * public/data/nodes/<id>/ (written by bridge/convert.py) against the shared clip clock.
 * The Control selector picks the PPO, LQF or round-robin timeline; there is no device.
 */
/** The series is sampled every 5 s; counts on the feeds follow it. */
const SERIES_STEP_S = 5

interface TimelineFile {
  mode: Mode
  run: string
  processedS: number
  timeline: Decision[]
  series: SeriesPoint[]
  cycle?: RoundRobinCycle
}

interface Loaded {
  timelines: Partial<Record<Mode, TimelineFile>>
  evidence: Evidence
}

async function getJson<T>(base: string, name: string): Promise<T> {
  const res = await fetch(`${base}${name}`)
  if (!res.ok) throw new Error(`Could not load ${name}: ${res.status}`)
  return (await res.json()) as T
}

/** Latest series point with `t <= time`. */
function seriesAt(series: SeriesPoint[], time: number): { point: SeriesPoint | undefined; index: number } {
  const index = Math.min(series.length - 1, Math.max(0, Math.floor(time / SERIES_STEP_S)))
  return { point: series[index], index }
}

export class StaticDataSource implements DataSource {
  private mode: Mode
  private readonly scope: string
  private readonly loaded: Promise<Loaded>
  private readonly clock: ClipClock
  private readonly listeners = new Set<() => void>()
  private readonly modeListeners = new Set<(m: Mode) => void>()
  private history: ModeChange[] = []
  private data: Loaded | null = null

  constructor(clock: ClipClock, base: string, nodeId: string) {
    this.clock = clock
    this.scope = `static.${nodeId}`
    this.mode = loadMode(this.scope)
    this.loaded = this.load(base)
    this.loaded.then((l) => (this.data = l), () => {})
    clock.subscribe(() => this.listeners.forEach((l) => l()))
  }

  private async load(base: string): Promise<Loaded> {
    const [runInfo, observed, simulation, ppo, rr] = await Promise.all([
      getJson<RunInfo>(base, 'run_info.json'),
      getJson<ObservedMetrics>(base, 'observed_metrics.json'),
      getJson<SimulationMetrics>(base, 'simulation_metrics.json'),
      getJson<TimelineFile>(base, 'ppo_timeline.json'),
      getJson<TimelineFile>(base, 'round_robin_timeline.json'),
    ])
    // LQF exists only when its replay ran; nothing is shown for it otherwise.
    const lqf = runInfo.modes.lqf ? await getJson<TimelineFile>(base, 'lqf_timeline.json') : undefined
    if (!rr.cycle) throw new Error('round_robin_timeline.json has no cycle')
    const timelines: Partial<Record<Mode, TimelineFile>> = { ppo, round_robin: rr, ...(lqf ? { lqf } : {}) }
    if (!timelines[this.mode]) this.mode = 'ppo'
    this.history = [{ at: new Date().toISOString(), to: this.mode, source: 'recorded runs loaded' }]
    this.clock.setDuration(runInfo.clipS)
    const series: Partial<Record<Mode, SeriesPoint[]>> = {}
    for (const [m, tl] of Object.entries(timelines)) series[m as Mode] = tl.series
    return { timelines, evidence: { runInfo, observed, simulation, series, cycle: rr.cycle } }
  }

  async getMode(): Promise<Mode> {
    await this.loaded
    return this.mode
  }

  async setMode(m: Mode): Promise<Mode> {
    const { timelines } = await this.loaded
    if (!timelines[m]) throw new Error(`No recorded ${m} run for this junction`)
    if (m === this.mode) return m
    this.history.unshift({ at: new Date().toISOString(), from: this.mode, to: m, source: 'timeline switched here' })
    this.mode = m
    saveMode(this.scope, m)
    this.listeners.forEach((l) => l())
    this.modeListeners.forEach((l) => l(m))
    return m
  }

  onModeChange(cb: (m: Mode) => void): () => void {
    this.modeListeners.add(cb)
    return () => this.modeListeners.delete(cb)
  }

  async getAvailableModes(): Promise<Record<Mode, boolean>> {
    const { timelines } = await this.loaded
    return { ppo: !!timelines.ppo, lqf: !!timelines.lqf, round_robin: !!timelines.round_robin }
  }

  /** No device is connected when replaying recorded runs: every value is a placeholder. */
  async getStatus(): Promise<DeviceStatus> {
    const { evidence } = await this.loaded
    const last = this.history.find((h) => h.from)
    return {
      piOnline: false,
      esp32: false,
      cameras: evidence.runInfo.cameras.cameras.length,
      camerasLabel: evidence.runInfo.cameras.label,
      placeholder: true,
      failsafe: { active: false, applicable: false, reason: evidence.runInfo.failsafe },
      lastSwitch: last?.from ? { at: last.at, from: last.from, to: last.to } : undefined,
    }
  }

  async getModeHistory(): Promise<ModeChange[]> {
    await this.loaded
    return [...this.history]
  }

  decisionAt(t: number): Decision | null {
    const tl = this.data?.timelines[this.mode]
    if (!tl) return null
    const d = decisionAt(tl.timeline, t)
    const { point } = seriesAt(tl.series, t)
    // Counts follow the 5 s series; the segment itself (timing, arms) is unchanged.
    return point ? { ...d, queue: point.queue, vehicles: point.vehicles } : d
  }

  async getTimelines(): Promise<Partial<Record<Mode, Decision[]>>> {
    const { timelines } = await this.loaded
    const out: Partial<Record<Mode, Decision[]>> = {}
    for (const [m, tl] of Object.entries(timelines)) out[m as Mode] = tl.timeline
    return out
  }

  subscribeDecisions(cb: (d: Decision) => void): () => void {
    let data: Loaded | null = null
    let lastKey = ''
    let live = true
    const check = () => {
      const tl = data?.timelines[this.mode]
      if (!tl) return
      const t = this.clock.now()
      const d = decisionAt(tl.timeline, t)
      const key = `${this.mode}:${d.t}:${seriesAt(tl.series, t).index}`
      if (key === lastKey) return
      lastKey = key
      const out = this.decisionAt(t)
      if (out) cb(out)
    }
    this.loaded.then(
      (l) => {
        if (!live) return
        data = l
        check()
      },
      () => {},
    )
    this.listeners.add(check)
    return () => {
      live = false
      this.listeners.delete(check)
    }
  }

  getMetrics(): Promise<Metrics> {
    return Promise.reject(new Error('Recorded runs have no simulated metrics; see the evidence sections.'))
  }

  async getEvidence(): Promise<Evidence | null> {
    return (await this.loaded).evidence
  }
}
