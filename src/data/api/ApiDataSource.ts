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
  SeriesPoint,
  SimulationMetrics,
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
}

type Push =
  | Hello
  | { type: 'clock'; clipT: number; loop: number; mode: Mode }
  | { type: 'mode'; mode: Mode }
  | { type: 'loop'; loop: number; clipS: number }
  | { type: 'series'; mode: Mode; point: SeriesPoint }
  | { type: 'status'; state: string; error?: string }
  | { type: 'paused'; paused: boolean; clipT: number }

interface StaticEvidence {
  runInfo: RunInfo
  simulation: SimulationMetrics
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
  private readonly clock: ClipClock
  private readonly staticBase: string
  private mode: Mode | null = null
  private loop = -1
  private timeline: Decision[] = []
  private series: Record<Mode, SeriesPoint[]> = { ppo: [], lqf: [], round_robin: [] }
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
      if (isDecision(msg)) this.upsert(msg)
      else console.warn('[live] dropped a message that is not a Decision', msg)
      return
    }
    const m = msg as Push
    switch (m.type) {
      case 'hello':
        this.clock.setDuration(m.clipS)
        if (m.loop !== this.loop) this.resetLoop(m.loop)
        this.clock.follow(m.clipT, m.paused)
        this.setModeFromServer(m.mode)
        break
      case 'clock':
        if (m.loop !== this.loop) this.resetLoop(m.loop)
        this.clock.follow(m.clipT)
        break
      case 'mode':
        this.setModeFromServer(m.mode)
        break
      case 'paused':
        this.clock.follow(m.clipT, m.paused)
        break
      case 'loop':
        this.resetLoop(m.loop)
        break
      case 'series':
        if (isMode(m.mode) && isSeriesPoint(m.point)) {
          const s = this.series[m.mode]
          if (!s.length || s[s.length - 1].t < m.point.t) s.push(m.point)
          this.changed()
        }
        break
    }
  }

  private resetLoop(loop: number): void {
    this.loop = loop
    this.timeline = []
    this.series = { ppo: [], lqf: [], round_robin: [] }
    this.changed()
  }

  /** A segment arrives again when it is extended or closed; `t` identifies it within a loop. */
  private upsert(d: Decision): void {
    const i = this.timeline.findIndex((x) => x.t === d.t)
    if (i >= 0) this.timeline[i] = d
    else {
      this.timeline.push(d)
      this.timeline.sort((a, b) => a.t - b.t)
    }
    this.changed()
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

  /** The segment in force at clip time `t` this loop, with the latest live counts. */
  decisionAt(t: number): Decision | null {
    if (!this.timeline.length) return null
    const d = decisionAt(this.timeline, t)
    const s = this.mode ? this.series[this.mode] : []
    let point: SeriesPoint | undefined
    for (let i = s.length - 1; i >= 0; i--) {
      if (s[i].t <= t) {
        point = s[i]
        break
      }
    }
    return point ? { ...d, queue: point.queue, vehicles: point.vehicles } : d
  }

  /** This loop's live timeline, under the mode that is running (the signal there is just one). */
  async getTimelines(): Promise<Partial<Record<Mode, Decision[]>>> {
    const mode = await this.getMode()
    return { [mode]: [...this.timeline] }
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

  private loadStaticEvidence(): Promise<StaticEvidence> {
    if (!this.staticEvidence) {
      const base = this.staticBase
      this.staticEvidence = Promise.all([
        getJson<RunInfo>(`${base}run_info.json`),
        getJson<SimulationMetrics>(`${base}simulation_metrics.json`),
        getJson<{ cycle?: RoundRobinCycle }>(`${base}round_robin_timeline.json`),
      ]).then(([runInfo, simulation, rr]) => {
        if (!rr.cycle) throw new Error('round_robin_timeline.json has no cycle')
        return { runInfo, simulation, cycle: rr.cycle }
      })
      this.staticEvidence.catch(() => (this.staticEvidence = null))
    }
    return this.staticEvidence
  }
}
