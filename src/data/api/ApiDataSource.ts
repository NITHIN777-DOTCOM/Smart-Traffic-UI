import type { ClipClock } from '../clock'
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
  ObservedMetrics,
  RoundRobinCycle,
  RunInfo,
  SimulationMetrics,
  SeriesPoint,
} from '../types'
import { isDecision, isMode, isSeriesPoint } from './guards'

/**
 * The live backend (bridge/server, started by bridge/run_live.ps1): the model runs on the
 * three clips in real time and pushes every decision over /ws/decisions.
 *
 * Same origin by default (the backend serves the built UI); VITE_API_BASE_URL or a node's
 * apiBaseUrl can point elsewhere. The clock follows the server's clip time; its pause
 * button pauses the backend's model loop (POST /api/pause, /api/resume). When the
 * backend is unreachable the state goes `offline` (the UI shows how to start it) and the
 * socket keeps retrying with backoff.
 *
 * Recorded reference material (model provenance, SUMO results, the round-robin cycle)
 * still comes from the static evidence JSON in <base>data/; the observed metrics and the
 * per-arm series come live from /api/live/evidence.
 */
export type BackendState = 'connecting' | 'online' | 'offline'

/** One backend per page: its connection state, for the "backend offline" banner. */
const backend = { state: 'connecting' as BackendState, listeners: new Set<() => void>() }

function setBackendState(s: BackendState) {
  if (backend.state === s) return
  backend.state = s
  backend.listeners.forEach((l) => l())
}

export const backendState = {
  get: (): BackendState => backend.state,
  subscribe: (cb: () => void): (() => void) => {
    backend.listeners.add(cb)
    return () => backend.listeners.delete(cb)
  },
}

/**
 * Dev only (`npm run dev`, then `?stress` in the URL): a hostile network for testing the junction
 * animation. Every Decision arrives 3 s late, is sent again 1.5 s after that, the previous
 * version of the same segment is replayed out of order, every third segment is preceded by a
 * wrong version (other arms), and the socket is dropped every 35 s. Never active in a build.
 */
const STRESS =
  import.meta.env.DEV && typeof window !== 'undefined' && new URLSearchParams(window.location.search).has('stress')
const STRESS_DELAY_MS = 3000
const STRESS_RECONNECT_MS = 35000

/** Reconnect delays: 1 s, doubling to 30 s. */
const RETRY_MIN_MS = 1000
const RETRY_MAX_MS = 30000

interface Hello {
  type: 'hello'
  mode: Mode
  loop: number
  clipT: number
  clipS: number
  state: string
  paused: boolean
  /** Identifies one backend run: a new value means the backend restarted. */
  startedAt: string
}

type Series = Record<Mode, SeriesPoint[]>
const emptySeries = (): Series => ({ ppo: [], lqf: [], round_robin: [] })

/** A segment the backend has closed (its clearance is known); an open one has none yet. */
const isClosed = (d: Decision) => (d.yellowS ?? 0) > 0 || (d.allRedS ?? 0) > 0

/**
 * The same segment again (same `t`): a closed version is final and a later open copy of it
 * (stale, re-sent) cannot reopen it; two open versions keep the longer green and every extension.
 */
export function mergeSegment(old: Decision, next: Decision): Decision {
  if (isClosed(old) && !isClosed(next)) return old
  if (isClosed(next)) return next
  const extendedAt = [...new Set([...(old.extendedAt ?? []), ...(next.extendedAt ?? [])])].sort((a, b) => a - b)
  return { ...next, durationS: Math.max(old.durationS, next.durationS), ...(extendedAt.length ? { extendedAt } : {}) }
}

type Push =
  | Hello
  | { type: 'clock'; clipT: number; loop: number; mode: Mode }
  | { type: 'mode'; mode: Mode }
  | { type: 'loop'; loop: number; clipS: number }
  | { type: 'series'; mode: Mode; point: SeriesPoint }
  | { type: 'status'; state: string; error?: string }
  | { type: 'paused'; paused: boolean; clipT: number }
  | { type: 'reset'; clipS: number }

interface StaticEvidence {
  runInfo: RunInfo
  simulation: SimulationMetrics | null
  cycle: RoundRobinCycle
}

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, init)
  } catch (e) {
    setBackendState('offline')
    throw e
  }
  if (!res.ok) {
    const detail = await res.text().catch(() => '')
    throw new Error(`${init?.method ?? 'GET'} ${url} failed: ${res.status}${detail ? ` ${detail}` : ''}`)
  }
  return (await res.json()) as T
}

export class ApiDataSource implements DataSource {
  readonly live = true
  readonly evidencePollMs = 5000
  private readonly base: string
  private readonly staticBase: string
  private readonly clock: ClipClock
  private mode: Mode | null = null
  /** The backend run (hello.startedAt) and its current clip loop and clip time. */
  private session: string | null = null
  private loop = -1
  private serverT = 0
  /**
   * Signal segments and 5 s series per clip loop. The previous loop is kept: around 10:00 → 0:00
   * the local clock and the server can be on either side of the wrap for a moment.
   */
  private readonly timelines = new Map<number, Decision[]>()
  private readonly seriesByLoop = new Map<number, Series>()
  private readonly modeListeners = new Set<(m: Mode) => void>()
  private readonly changeListeners = new Set<() => void>()
  private ws: WebSocket | null = null
  private retryMs = RETRY_MIN_MS
  private staticEvidence: Promise<StaticEvidence> | null = null

  constructor(clock: ClipClock, base = import.meta.env.VITE_API_BASE_URL ?? '', staticBase = '') {
    this.clock = clock
    this.base = base.replace(/\/$/, '')
    this.staticBase = staticBase
    clock.setRemote({ pause: () => this.hold(true), resume: () => this.hold(false) })
    this.connect()
    if (STRESS) {
      console.warn('[live] STRESS: late, repeated, stale and wrong decisions; reconnect every 35 s')
      setInterval(() => this.ws?.close(), STRESS_RECONNECT_MS)
    }
  }

  private stressCount = 0
  private readonly stressLast = new Map<number, Decision>()

  /** STRESS: deliver one Decision late, twice, after a stale copy, sometimes after a wrong one. */
  private stress(d: Decision): void {
    const stale = this.stressLast.get(d.t)
    this.stressLast.set(d.t, d)
    const n = this.stressCount++
    const loop = this.loop
    if (n % 3 === 0) {
      const others = (['west', 'east', 'south'] as const).filter((a) => !d.arms.includes(a))
      const wrong = { ...d, arms: [others[n % others.length]], durationS: d.durationS + 1 }
      setTimeout(() => this.upsert(wrong, loop), STRESS_DELAY_MS - 500)
    }
    setTimeout(() => this.upsert(d, loop), STRESS_DELAY_MS)
    setTimeout(() => this.upsert(d, loop), STRESS_DELAY_MS + 1500)
    if (stale) setTimeout(() => this.upsert(stale, loop), STRESS_DELAY_MS + 2000)
  }

  /** Pause or resume the backend's loop; the clock follows the clip time it stopped (or restarted) at. */
  private async hold(pause: boolean): Promise<void> {
    const live = await getJson<{ clipT: number; paused: boolean }>(`${this.base}/api/${pause ? 'pause' : 'resume'}`, {
      method: 'POST',
    })
    this.clock.follow(live.clipT, live.paused)
  }

  // ---- WebSocket ---------------------------------------------------------------------
  private connect(): void {
    const url = new URL(`${this.base}/ws/decisions`, window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    let ws: WebSocket
    try {
      ws = new WebSocket(url)
    } catch {
      this.retry()
      return
    }
    this.ws = ws
    ws.onopen = () => {
      this.retryMs = RETRY_MIN_MS
      setBackendState('online')
    }
    ws.onmessage = (e) => {
      try {
        this.receive(JSON.parse(e.data as string) as unknown)
      } catch (err) {
        console.warn('[live] bad message', err)
      }
    }
    ws.onclose = () => {
      if (this.ws !== ws) return
      this.ws = null
      setBackendState('offline')
      this.retry()
    }
  }

  private retry(): void {
    const wait = this.retryMs
    this.retryMs = Math.min(RETRY_MAX_MS, this.retryMs * 2)
    setTimeout(() => this.connect(), wait)
  }

  private receive(msg: unknown): void {
    if (typeof msg !== 'object' || msg === null) return
    if (!('type' in msg)) {
      if (isDecision(msg)) {
        if (STRESS) this.stress(msg)
        else this.upsert(msg)
      } else console.warn('[live] dropped a message that is not a Decision', msg)
      return
    }
    const m = msg as Push
    switch (m.type) {
      case 'hello':
        // A restarted backend: its segments replace the old run's. Only the signal state changes;
        // the junction animation keeps every vehicle where it is.
        if (m.startedAt !== this.session) {
          this.session = m.startedAt
          this.timelines.clear()
          this.seriesByLoop.clear()
        }
        this.clock.setDuration(m.clipS)
        if (m.loop !== this.loop) this.resetLoop(m.loop)
        this.serverT = m.clipT
        this.clock.follow(m.clipT, m.paused)
        this.setModeFromServer(m.mode)
        break
      case 'clock':
        if (m.loop !== this.loop) this.resetLoop(m.loop)
        this.serverT = m.clipT
        this.clock.follow(m.clipT)
        break
      case 'mode':
        this.setModeFromServer(m.mode)
        break
      case 'paused':
        this.serverT = m.clipT
        this.clock.follow(m.clipT, m.paused)
        break
      case 'loop':
        this.resetLoop(m.loop)
        break
      case 'reset':
        // The model was restarted from 0:00 (Reset button, any viewer): start the page fresh.
        window.location.reload()
        break
      case 'series':
        if (isMode(m.mode) && isSeriesPoint(m.point)) {
          const s = this.seriesFor(this.loop)[m.mode]
          if (!s.length || s[s.length - 1].t < m.point.t) s.push(m.point)
          this.changed()
        }
        break
    }
  }

  /** A new clip loop: start its timeline; keep the previous loop's until the local clock wraps too. */
  private resetLoop(loop: number): void {
    this.loop = loop
    if (!this.timelines.has(loop)) this.timelines.set(loop, [])
    for (const k of [...this.timelines.keys()]) if (k < loop - 1 || k > loop) this.timelines.delete(k)
    for (const k of [...this.seriesByLoop.keys()]) if (k < loop - 1 || k > loop) this.seriesByLoop.delete(k)
    this.changed()
  }

  private seriesFor(loop: number): Series {
    let s = this.seriesByLoop.get(loop)
    if (!s) this.seriesByLoop.set(loop, (s = emptySeries()))
    return s
  }

  /**
   * A segment arrives again when it is extended or closed, and may arrive late, twice or out of
   * order; `t` identifies it within a loop and the versions are merged (mergeSegment).
   */
  private upsert(d: Decision, loop = this.loop): void {
    let tl = this.timelines.get(loop)
    if (!tl) this.timelines.set(loop, (tl = []))
    const i = tl.findIndex((x) => x.t === d.t)
    if (i >= 0) tl[i] = mergeSegment(tl[i], d)
    else {
      tl.push(d)
      tl.sort((a, b) => a.t - b.t)
    }
    this.changed()
  }

  /**
   * Where clip time `t` (the local clock) falls: the server's loop, or the previous one while
   * the server has wrapped to 0:00 and we have not. Ahead of the server across the wrap, the
   * segment in force at the end of the server's loop still holds: read it there.
   */
  private locate(t: number): { tl: Decision[]; series: Series; at: number } {
    const half = this.clock.duration / 2
    let loop = this.loop
    let at = t
    if (t - this.serverT > half && this.timelines.get(loop - 1)?.length) loop -= 1
    else if (this.serverT - t > half) at = t + this.clock.duration
    return { tl: this.timelines.get(loop) ?? [], series: this.seriesFor(loop), at }
  }

  private setModeFromServer(m: Mode): void {
    if (!isMode(m) || m === this.mode) return
    this.mode = m
    this.modeListeners.forEach((l) => l(m))
  }

  private changed(): void {
    this.changeListeners.forEach((l) => l())
  }

  // ---- DataSource ----------------------------------------------------------------------
  async getMode(): Promise<Mode> {
    if (this.mode) return this.mode
    const body = await getJson<{ mode: Mode }>(`${this.base}/api/mode`)
    this.mode = body.mode
    return body.mode
  }

  /** Resolves once the backend has run the yellow + all-red clearance and the new green is on. */
  async setMode(m: Mode): Promise<Mode> {
    const body = await getJson<{ mode: Mode }>(`${this.base}/api/mode`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: m }),
    })
    this.setModeFromServer(body.mode)
    return body.mode
  }

  onModeChange(cb: (m: Mode) => void): () => void {
    this.modeListeners.add(cb)
    return () => this.modeListeners.delete(cb)
  }

  getStatus(): Promise<DeviceStatus> {
    return getJson<DeviceStatus>(`${this.base}/api/status`)
  }

  getModeHistory(): Promise<ModeChange[]> {
    return getJson<ModeChange[]>(`${this.base}/api/mode/history`)
  }

  getMetrics(range: MetricsRange): Promise<Metrics> {
    return getJson<Metrics>(`${this.base}/api/metrics?range=${range}`)
  }

  getAvailableModes(): Promise<Record<Mode, boolean>> {
    return getJson<Record<Mode, boolean>>(`${this.base}/api/modes`)
  }

  /** The segment in force at clip time `t`, with the latest live counts. */
  decisionAt(t: number): Decision | null {
    const { tl, series, at } = this.locate(t)
    if (!tl.length) return null
    const d = decisionAt(tl, at)
    const s = this.mode ? series[this.mode] : []
    let point: SeriesPoint | undefined
    for (let i = s.length - 1; i >= 0; i--) {
      if (s[i].t <= at) {
        point = s[i]
        break
      }
    }
    return point ? { ...d, queue: point.queue, vehicles: point.vehicles } : d
  }

  /** This loop's live timeline, under the mode that is running (the signal there is just one). */
  async getTimelines(): Promise<Partial<Record<Mode, Decision[]>>> {
    const mode = await this.getMode()
    return { [mode]: [...(this.timelines.get(this.loop) ?? [])] }
  }

  subscribeDecisions(cb: (d: Decision) => void): () => void {
    let lastKey = ''
    const check = () => {
      const t = this.clock.now()
      const d = this.decisionAt(t)
      if (!d) return
      const key = `${this.loop}:${d.t}:${d.durationS}:${d.yellowS}:${d.queue.west}:${d.queue.east}:${d.queue.south}`
      if (key === lastKey) return
      lastKey = key
      cb(d)
    }
    check()
    this.changeListeners.add(check)
    const unsubClock = this.clock.subscribe(check)
    return () => {
      this.changeListeners.delete(check)
      unsubClock()
    }
  }

  /** Recorded reference material (static JSON) plus this loop's live observed metrics and series. */
  async getEvidence(): Promise<Evidence | null> {
    const [ref, live, modes] = await Promise.all([
      this.loadStaticEvidence(),
      getJson<{ observed: ObservedMetrics; series: Record<Mode, SeriesPoint[]> }>(`${this.base}/api/live/evidence`),
      this.getAvailableModes(),
    ])
    return {
      runInfo: { ...ref.runInfo, modes },
      simulation: ref.simulation,
      cycle: ref.cycle,
      observed: live.observed,
      series: live.series,
    }
  }

  /**
   * Run description from the running backend (GET /api/info). The only saved file read in live mode is
   * the SUMO comparison behind the Why PPO? panel (simulation_metrics.json), clearly labelled as simulation.
   */
  private loadStaticEvidence(): Promise<StaticEvidence> {
    if (!this.staticEvidence) {
      const sim = getJson<SimulationMetrics>(`${this.staticBase}simulation_metrics.json`).catch(() => null)
      this.staticEvidence = Promise.all([
        getJson<{ runInfo: RunInfo; cycle: RoundRobinCycle }>(`${this.base}/api/info`),
        sim,
      ]).then(([{ runInfo, cycle }, simulation]) => ({ runInfo, simulation, cycle }))
      this.staticEvidence.catch(() => (this.staticEvidence = null))
    }
    return this.staticEvidence
  }
}
