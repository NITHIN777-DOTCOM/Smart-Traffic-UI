import type { ClipClock } from '../clock'
import { loadMode, saveMode } from '../modeStorage'
import { decisionAt } from '../signals'
import type {
  DataSource,
  Decision,
  DeviceStatus,
  Evidence,
  Metrics,
  MetricsRange,
  Mode,
  ModeChange,
} from '../types'
import ppoTimeline from './ppo_timeline.json'
import {
  adaptivePolicy,
  CLIP_S,
  CLIP_SEED,
  downsample,
  longestQueueFirst,
  makeArrivals,
  replay,
  roundRobin,
  SESSION_S,
  SESSION_SEED,
  simulate,
  type Controller,
  summarise,
} from './sim'

/** Simulated Pi round-trip plus clearance before a mode switch is confirmed. */
const SWITCH_LATENCY_MS = 1800

const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString()
const delay = <T,>(value: T, ms = 120) => new Promise<T>((r) => setTimeout(() => r(value), ms))

/**
 * Mock backend (sample data). PPO mode replays ppo_timeline.json against the shared clip
 * clock; LQF and round robin run on the mock simulator. It remembers its mode across
 * refreshes, like the real controller would.
 */
export class MockDataSource implements DataSource {
  private readonly scope: string
  private mode: Mode
  // Newest first, ending in the current mode.
  private history: ModeChange[] = [
    { at: minutesAgo(4), from: 'round_robin' as const, to: 'ppo' as const, source: 'from this dashboard' },
    { at: minutesAgo(19), from: 'ppo' as const, to: 'round_robin' as const, source: 'from this dashboard' },
    { at: minutesAgo(42), to: 'round_robin' as const, source: 'on boot' },
  ].filter((h, i) => i > 0 || h.to === this.mode)
  private readonly timelines: Record<Mode, Decision[]>
  private readonly clock: ClipClock
  private readonly listeners = new Set<() => void>()
  private readonly modeListeners = new Set<(m: Mode) => void>()
  private metricsCache = new Map<MetricsRange, Metrics>()

  constructor(clock: ClipClock, nodeId: string) {
    this.clock = clock
    this.scope = `mock.${nodeId}`
    this.mode = loadMode(this.scope)
    this.timelines = {
      ppo: ppoTimeline as Decision[],
      lqf: buildTimeline(longestQueueFirst()),
      round_robin: buildTimeline(roundRobin()),
    }
    clock.subscribe(() => this.listeners.forEach((l) => l()))
  }

  getMode(): Promise<Mode> {
    return delay(this.mode)
  }

  async setMode(m: Mode): Promise<Mode> {
    if (m === this.mode) return m
    await delay(null, SWITCH_LATENCY_MS)
    this.history.unshift({ at: new Date().toISOString(), from: this.mode, to: m, source: 'from this dashboard' })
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

  getStatus(): Promise<DeviceStatus> {
    const last = this.history.find((h) => h.from)
    return delay({
      piOnline: true,
      ip: '192.168.1.42',
      esp32: true,
      cameras: 3,
      failsafe: { active: false, applicable: true, reason: null },
      lastSwitch: last?.from ? { at: last.at, from: last.from, to: last.to } : undefined,
    })
  }

  getModeHistory(): Promise<ModeChange[]> {
    return delay([...this.history])
  }

  async getTimelines(): Promise<Partial<Record<Mode, Decision[]>>> {
    return this.timelines
  }

  decisionAt(t: number): Decision {
    return decisionAt(this.timelines[this.mode], t)
  }

  subscribeDecisions(cb: (d: Decision) => void): () => void {
    let current: Decision | undefined
    const check = () => {
      const d = decisionAt(this.timelines[this.mode], this.clock.now())
      if (d !== current) {
        current = d
        cb(d)
      }
    }
    this.listeners.add(check)
    check()
    return () => this.listeners.delete(check)
  }

  getMetrics(range: MetricsRange): Promise<Metrics> {
    let m = this.metricsCache.get(range)
    if (!m) {
      m = buildMetrics(range, this.timelines.ppo)
      this.metricsCache.set(range, m)
    }
    return delay(m, 250)
  }

  getAvailableModes(): Promise<Record<Mode, boolean>> {
    return delay({ ppo: true, lqf: true, round_robin: true })
  }

  /** The mock has no recorded runs behind it. */
  getEvidence(): Promise<Evidence | null> {
    return delay(null)
  }
}

function buildTimeline(controller: Controller): Decision[] {
  return simulate(controller, makeArrivals(CLIP_S, CLIP_SEED), CLIP_S, { seed: CLIP_SEED }).decisions
}

function buildMetrics(range: MetricsRange, clipTimeline: Decision[]): Metrics {
  const horizonS = range === 'clip' ? CLIP_S : SESSION_S
  const arrivals = range === 'clip' ? makeArrivals(CLIP_S, CLIP_SEED) : makeArrivals(SESSION_S, SESSION_SEED)
  const ppo = simulate(range === 'clip' ? replay(clipTimeline) : adaptivePolicy(), arrivals, horizonS, {
    seed: CLIP_SEED,
  })
  const rr = simulate(roundRobin(), arrivals, horizonS)
  const step = range === 'clip' ? 15 : 60
  const ppoSeries = downsample(ppo.queueTotal, step)
  const rrSeries = downsample(rr.queueTotal, step)
  return {
    range,
    horizonS,
    ppo: summarise(ppo),
    roundRobin: summarise(rr),
    queueSeries: ppoSeries.map((p, i) => ({ t: p.t, ppo: p.v, roundRobin: rrSeries[i].v })),
    decisions: { ppo: range === 'clip' ? clipTimeline : ppo.decisions, roundRobin: rr.decisions },
  }
}
