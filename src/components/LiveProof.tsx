import { useEffect, useRef, useState } from 'react'
import { dataSourceKind } from '../data'
import { useNode } from '../data/hooks'
import { formatClock } from '../data/signals'
import { Minimizable } from './Minimizable'

/** GET /api/system (bridge/server/app.py): the device and the model, straight from the backend. */
export interface SystemInfo {
  device: { model: string; os: string; arch: string; hostname: string; ip: string | null; cores: number }
  cpu: { percent: number | null; processPercent: number | null }
  tempC: number | null
  mem: { usedMb: number; totalMb: number } | null
  torch: { version: string | null; threads: number | null }
  live: {
    state: string
    mode: string
    decisions: number
    steps: number
    perceptionHz: number | null
    latencyMs: { mean: number; p95: number } | null
    sessionS: number
    paused: boolean
  }
  latencies: number[]
  log: { t: number; kind: 'perception' | 'decision' | 'override' | 'info'; text: string }[]
}

const POLL_MS = 2000
// The preview build (VITE_PREVIEW=1, no backend) shows clearly marked sample values instead.
const PREVIEW = import.meta.env.VITE_PREVIEW === '1'

export function LiveProof() {
  const { node } = useNode()
  const base = (node.apiBaseUrl ?? import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
  const [info, setInfo] = useState<SystemInfo | null>(null)
  const [offline, setOffline] = useState(false)
  const [updatedAt, setUpdatedAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [paused, setPaused] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const sample = useRef<ReturnType<typeof makeSample> | null>(null)

  useEffect(() => {
    let alive = true
    const tick = async () => {
      if (dataSourceKind === 'api' && !PREVIEW) {
        try {
          const r = await fetch(`${base}/api/system`, { cache: 'no-store' })
          if (!r.ok) throw new Error(String(r.status))
          const j = (await r.json()) as SystemInfo
          if (alive) {
            setInfo(j)
            setOffline(false)
            setUpdatedAt(Date.now())
          }
        } catch {
          if (alive) setOffline(true)
        }
      } else {
        sample.current ??= makeSample()
        if (alive) {
          setInfo(sample.current.next())
          setUpdatedAt(Date.now())
        }
      }
    }
    tick()
    const id = window.setInterval(tick, POLL_MS)
    const clockId = window.setInterval(() => setNow(Date.now()), 1000)
    return () => {
      alive = false
      window.clearInterval(id)
      window.clearInterval(clockId)
    }
  }, [base])

  // Keep the log scrolled to the newest line unless the viewer paused it.
  useEffect(() => {
    if (!paused && box.current) box.current.scrollTop = box.current.scrollHeight
  }, [info, paused])

  const [frozen, setFrozen] = useState<SystemInfo['log']>([])
  useEffect(() => {
    if (!paused && info) setFrozen(info.log)
  }, [info, paused])

  const age = updatedAt === null ? null : Math.max(0, Math.round((now - updatedAt) / 1000))
  const stale = age !== null && age > 10
  const running = !!info && !offline && !stale && info.live.state === 'running'
  const lat = info?.latencies ?? []
  const maxLat = Math.max(1, ...lat)
  const mem = info?.mem

  return (
    <section aria-labelledby="proof-h" className="evidence-section">
      <div className="section-head">
        <h2 id="proof-h">Live results</h2>
        <p className="muted">
          {PREVIEW || dataSourceKind !== 'api' ? 'Preview with sample values. On the Pi these come from the running model.' : 'Read from the device every 2 s.'}
          {age !== null && <span className={stale ? ' proof-stale' : ''}> · updated {age === 0 ? 'just now' : `${age} s ago`}</span>}
        </p>
      </div>
      <div className="proof">
        <Minimizable id="live-device" title="Device">
        <div className="card proof-dev">
          <h2>
            <span className={`live-dot${running ? '' : ' off'}`} />
            {offline ? 'Backend not reachable' : info ? info.device.model : 'Connecting…'}
          </h2>
          {info && !offline && (
            <span className="muted sub">
              {info.device.os} · {info.device.arch} · {info.device.cores} cores{info.device.ip ? ` · ${info.device.ip}` : ''}
            </span>
          )}
          <Tile label="Model" value={info ? (info.live.paused ? 'Paused' : running ? 'Running' : info.live.state) : '—'} />
          <Tile label="Decisions made" value={info ? String(info.live.decisions) : '—'} />
          <Tile label="CPU load" value={pctText(info?.cpu.percent)} meter={info?.cpu.percent ?? undefined} />
          <Tile
            label="Memory"
            value={mem ? `${(mem.usedMb / 1024).toFixed(1)} / ${(mem.totalMb / 1024).toFixed(1)} GB` : '—'}
            meter={mem ? (mem.usedMb / mem.totalMb) * 100 : undefined}
          />
          <Tile label="Frames analysed" value={info?.live.perceptionHz != null ? `${info.live.perceptionHz.toFixed(1)} /s` : '—'} />
          <div className="proof-tile proof-spark">
            <small>Model time per step, last {lat.length || 40}</small>
            <strong>{info?.live.latencyMs ? `${Math.round(info.live.latencyMs.mean)} ms avg` : '—'}</strong>
            <div className="spark" aria-hidden="true">
              {lat.map((v, i) => (
                <i key={i} style={{ height: `${(v / maxLat) * 100}%` }} />
              ))}
            </div>
          </div>
          {info?.torch.version && (
            <span className="muted sub" style={{ marginTop: 0 }}>
              PyTorch {info.torch.version}
              {info.torch.threads ? ` · ${info.torch.threads} threads` : ''}
            </span>
          )}
        </div>
        </Minimizable>
        <Minimizable id="live-log" title="Model log">
        <div className="card proof-log">
          <div className="chart-head">
            <h2>Model log</h2>
            <button type="button" className="btn" onClick={() => setPaused((p) => !p)}>
              {paused ? 'Resume' : 'Pause'}
            </button>
          </div>
          <div className="proof-lines" ref={box} aria-live="off">
            {frozen.length === 0 && <span className="muted">{offline ? 'Start the backend with bash start.sh' : 'Waiting for the first step…'}</span>}
            {frozen.map((l, i) => (
              <div key={`${l.t}-${i}`}>
                <span className="t">{formatClock(l.t)}</span>
                {'  '}
                <span className={l.kind === 'decision' ? 'decision' : l.kind === 'override' ? 'warn' : l.kind === 'info' ? 'ok' : ''}>{l.text}</span>
              </div>
            ))}
          </div>
        </div>
        </Minimizable>
      </div>
    </section>
  )
}

function Tile({ label, value, meter }: { label: string; value: string; meter?: number }) {
  return (
    <div className="proof-tile">
      <small>{label}</small>
      <strong>{value}</strong>
      {meter !== undefined && (
        <div className="meter">
          <i style={{ width: `${Math.max(0, Math.min(100, meter))}%` }} />
        </div>
      )}
    </div>
  )
}

const pctText = (p: number | null | undefined) => (p == null ? '—' : `${Math.round(p)}%`)

/** Preview-only sample feed (no backend). Clearly labelled in the section header. */
function makeSample() {
  const arms = ['W', 'E', 'S']
  const names = ['West', 'East', 'South']
  const r = (a: number, b: number) => a + Math.random() * (b - a)
  let t = 0
  let decisions = 0
  const log: SystemInfo['log'] = [{ t: 0, kind: 'info', text: 'backend started · PPO model loaded (CPU, 4 threads)' }]
  const latencies: number[] = []
  return {
    next(): SystemInfo {
      t += 2
      const q = arms.map(() => Math.round(r(2, 15)))
      log.push({ t, kind: 'perception', text: `vehicles  W ${q[0]} · E ${q[1]} · S ${q[2]} · ${r(2.6, 3.4).toFixed(1)} frames/s` })
      for (let i = 0; i < 6; i++) latencies.push(Math.round(r(150, 320)))
      while (latencies.length > 40) latencies.shift()
      if (t % 30 === 0) {
        decisions++
        const i = q.indexOf(Math.max(...q))
        log.push({ t, kind: 'decision', text: `PPO → ${names[i]} green for ${[15, 20, 25, 30][decisions % 4]} s  (decision #${decisions})` })
        if (decisions % 5 === 0) log.push({ t, kind: 'override', text: 'safety governor: override (no consecutive green)' })
      }
      while (log.length > 120) log.shift()
      return {
        device: { model: 'Raspberry Pi 5 Model B Rev 1.1', os: 'Ubuntu 24.04.5 LTS', arch: 'aarch64', hostname: 'robot1-desktop', ip: '192.168.1.24', cores: 4 },
        cpu: { percent: r(55, 85), processPercent: r(180, 300) },
        tempC: r(58, 68),
        mem: { usedMb: r(2200, 2600), totalMb: 7937 },
        torch: { version: '2.14.1+cpu', threads: 4 },
        live: {
          state: 'running',
          mode: 'ppo',
          decisions,
          steps: t * 3,
          perceptionHz: r(2.6, 3.4),
          latencyMs: { mean: latencies.reduce((a, b) => a + b, 0) / latencies.length, p95: Math.max(...latencies) },
          sessionS: t,
          paused: false,
        },
        latencies: [...latencies],
        log: [...log],
      }
    },
  }
}
