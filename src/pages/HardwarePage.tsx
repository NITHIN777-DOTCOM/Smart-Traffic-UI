import { useEffect, useMemo, useState } from 'react'
import { ClockControls, ClockScrub } from '../components/ClockControls'
import { clock } from '../data'
import { useMode, useNode } from '../data/hooks'
import { ARM_LABEL, MODE_LABEL } from '../data/labels'
import { decisionAt, junctionStateAt } from '../data/signals'
import { MODES, type Arm, type Decision, type Mode } from '../data/types'
import { HEADS, MASK_ALL_RED, SERIAL, type Aspect, type Head } from '../hardware/protocol'
import {
  formatClipTime,
  HardwareSim,
  type HardwareSnapshot,
  type LogEntry,
  type ProgramSource,
  type PushCadence,
} from '../hardware/sim'
import './hardware.css'

const ARMS: Arm[] = ['west', 'east', 'south']
const LOG_SHOWN = 160

/** Timelines for every mode (the page switches modes locally, without touching the recorded data). */
function useTimelines(): Partial<Record<Mode, Decision[]>> | null {
  const { source } = useNode()
  const [tl, setTl] = useState<Partial<Record<Mode, Decision[]>> | null>(null)
  useEffect(() => {
    let live = true
    source.getTimelines?.().then((t) => live && setTl(t), () => live && setTl({}))
    return () => {
      live = false
    }
  }, [source])
  return tl
}

function programSource(tl: Partial<Record<Mode, Decision[]>>): ProgramSource {
  return (mode, t) => {
    const timeline = tl[mode] ?? tl.ppo ?? []
    if (!timeline.length) return { phase: 'all_red', arms: { west: 'red', east: 'red', south: 'red' }, clearanceLeftS: 0 }
    const st = junctionStateAt(decisionAt(timeline, t), t)
    return {
      phase: st.phase,
      arms: { west: st.arms.west.signal, east: st.arms.east.signal, south: st.arms.south.signal },
      clearanceLeftS: st.phase === 'green' ? 0 : st.nextDecisionS,
    }
  }
}

/** A key that changes only when something on screen changes, so React skips idle frames. */
const viewKey = (s: HardwareSnapshot, lastLog: number) =>
  [s.ledMask, s.mode, s.pendingMode, s.failsafe.reason, s.esp32.acking, s.esp32.watchdogTripped, s.cadence, s.lastTxT, s.lastRxT, lastLog, ...ARMS.map((a) => s.cameras[a].failures + (s.cameras[a].ok ? 'o' : 'x')), ...HEADS.map((h) => s.program[h])].join('|')

export function HardwarePage() {
  const { node } = useNode()
  const { mode: selected } = useMode()
  const timelines = useTimelines()
  const [sim, setSim] = useState<HardwareSim | null>(null)
  const [view, setView] = useState<{ snap: HardwareSnapshot; log: LogEntry[] } | null>(null)

  // One simulation per page load (triggers live only here; a reload starts afresh).
  useEffect(() => {
    if (!timelines || !selected || sim) return
    setSim(new HardwareSim(programSource(timelines), selected, clock.now()))
  }, [timelines, selected, sim])

  // Follow the shared clip clock: advance while playing, resync on seek or loop.
  useEffect(() => {
    if (!sim) return
    let raf = 0
    let seekId = clock.getSnapshot().seekId
    let key = ''
    const loop = () => {
      const snapC = clock.getSnapshot()
      const t = clock.now()
      const cur = sim.snapshot().t
      if (snapC.seekId !== seekId || t < cur - 0.5) {
        seekId = snapC.seekId
        sim.resync(t)
      } else {
        sim.advance(t)
      }
      const snap = sim.snapshot()
      const log = sim.log()
      const k = viewKey(snap, log.length ? log[log.length - 1].id : 0)
      if (k !== key) {
        key = k
        setView({ snap, log: log.slice(-LOG_SHOWN).reverse() })
      }
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
    return () => cancelAnimationFrame(raf)
  }, [sim])

  const available = useMemo(() => MODES.filter((m) => timelines?.[m]?.length), [timelines])

  return (
    <main className="page hardware-page">
      <div className="page-head">
        <div className="page-title">
          <div className="hw-title-row">
            <h1>Hardware</h1>
            <span className="pill sim-badge">Simulated hardware</span>
          </div>
          <p>
            {node.id} · what the Raspberry Pi and the ESP32 would do while replaying this run, using the message
            format, acknowledgements, timeouts and fail-safe rules from the PPO repo&apos;s edge runner and firmware.
          </p>
        </div>
        <ClockControls />
      </div>
      <ClockScrub label="Seek the clip" />

      {!view || !sim ? (
        <p className="muted">{timelines && !available.length ? 'No recorded timeline to drive the hardware.' : 'Loading…'}</p>
      ) : (
        <>
          <div className="hw-grid">
            <Diagram snap={view.snap} />
            <Controls snap={view.snap} sim={sim} available={available} />
          </div>
          <MessageLog entries={view.log} />
          <p className="muted hw-foot">
            Triggers change only this page&apos;s simulation, never the recorded data or the mode chosen on the
            Control page, and reset when the page reloads. Behaviour marked <span className="proposed-tag">proposed</span>{' '}
            is not defined in the PPO repo. The full contract is in docs/HARDWARE_API.md.
          </p>
        </>
      )}
    </main>
  )
}

// ---------- Diagram ----------

interface Box {
  x: number
  y: number
  w: number
  h: number
}

/** Two arrangements of the same diagram: left-to-right on wide screens, top-to-bottom on phones. */
interface Layout {
  vertical: boolean
  view: [number, number]
  cams: Record<Arm, Box>
  pi: Box
  esp: Box
  heads: Record<Head, { x: number; y: number }>
}

const WIDE: Layout = {
  vertical: false,
  view: [830, 370],
  cams: { west: { x: 22, y: 50, w: 98, h: 40 }, east: { x: 22, y: 160, w: 98, h: 40 }, south: { x: 22, y: 270, w: 98, h: 40 } },
  pi: { x: 240, y: 140, w: 150, h: 90 },
  esp: { x: 480, y: 140, w: 120, h: 90 },
  heads: { North: { x: 676, y: 40 }, East: { x: 676, y: 128 }, South: { x: 676, y: 216 }, West: { x: 676, y: 304 } },
}

const NARROW: Layout = {
  vertical: true,
  view: [360, 640],
  cams: { west: { x: 8, y: 14, w: 104, h: 40 }, east: { x: 128, y: 14, w: 104, h: 40 }, south: { x: 248, y: 14, w: 104, h: 40 } },
  pi: { x: 95, y: 130, w: 170, h: 84 },
  esp: { x: 105, y: 330, w: 150, h: 84 },
  heads: { North: { x: 52, y: 520 }, East: { x: 136, y: 520 }, South: { x: 220, y: 520 }, West: { x: 304, y: 520 } },
}

const HEAD_ARM: Partial<Record<Head, Arm>> = { West: 'west', East: 'east', South: 'south' }

function useNarrow(): boolean {
  const query = '(max-width: 640px)'
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const mq = window.matchMedia(query)
    const on = () => setNarrow(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return narrow
}

function Diagram({ snap }: { snap: HardwareSnapshot }) {
  const L = useNarrow() ? NARROW : WIDE
  const ackFailing = !snap.esp32.acking
  const leds = snap.leds
  const ledText = HEADS.filter((h) => h !== 'North').map((h) => `${h} ${leds[h]}`).join(', ')
  const { pi, esp } = L
  // Link end points: the Pi's and the ESP32's facing sides.
  const piOut = L.vertical ? { x: pi.x + pi.w / 2, y: pi.y + pi.h } : { x: pi.x + pi.w, y: pi.y + pi.h / 2 }
  const espIn = L.vertical ? { x: esp.x + esp.w / 2, y: esp.y } : { x: esp.x, y: esp.y + esp.h / 2 }
  const espOut = L.vertical ? { x: esp.x + esp.w / 2, y: esp.y + esp.h } : { x: esp.x + esp.w, y: esp.y + esp.h / 2 }
  const piIn = L.vertical ? { x: pi.x + pi.w / 2, y: pi.y } : { x: pi.x, y: pi.y + pi.h / 2 }
  const dir = L.vertical ? 'v' : 'h'
  return (
    <section className="card hw-diagram" aria-label="Hardware diagram">
      <h2 className="visually-hidden">Hardware diagram</h2>
      <svg
        viewBox={`0 0 ${L.view[0]} ${L.view[1]}`}
        role="img"
        aria-label={`Raspberry Pi linked to the ESP32 by USB serial; signal heads: ${ledText}${snap.failsafe.active ? '; fail-safe all-red' : ''}`}
      >
        {/* Cameras → Pi */}
        {ARMS.map((a) => {
          const ok = snap.cameras[a].ok
          const c = L.cams[a]
          const from = L.vertical ? { x: c.x + c.w / 2, y: c.y + c.h } : { x: c.x + c.w, y: c.y + c.h / 2 }
          const wire = L.vertical
            ? `M ${from.x} ${from.y} C ${from.x} ${from.y + 40}, ${piIn.x} ${piIn.y - 40}, ${piIn.x} ${piIn.y}`
            : `M ${from.x} ${from.y} C ${from.x + 60} ${from.y}, ${piIn.x - 50} ${piIn.y}, ${piIn.x} ${piIn.y}`
          return (
            <g key={a} className={`cam ${ok ? 'ok' : 'lost'}`}>
              <path d={wire} className="wire cam-wire" />
              <rect x={c.x} y={c.y} width={c.w} height={c.h} rx={8} className="box" />
              <circle cx={c.x + 20} cy={c.y + c.h / 2} r={8} className="lens" />
              <text x={c.x + 36} y={c.y + 17} className="box-title">
                {ARM_LABEL[a]}
              </text>
              <text x={c.x + 36} y={c.y + 32} className="box-sub">
                {ok ? 'camera' : `lost ${snap.cameras[a].failures}/3`}
              </text>
            </g>
          )
        })}
        {/* Pi */}
        <rect x={pi.x} y={pi.y} width={pi.w} height={pi.h} rx={12} className={`box pi${snap.failsafe.active ? ' alarm' : ''}`} />
        <text x={pi.x + pi.w / 2} y={pi.y + 30} textAnchor="middle" className="box-title">
          Raspberry Pi
        </text>
        <text x={pi.x + pi.w / 2} y={pi.y + 48} textAnchor="middle" className="box-sub">
          edge runner · {MODE_LABEL[snap.mode]}
        </text>
        <text x={pi.x + pi.w / 2} y={pi.y + 68} textAnchor="middle" className={`box-sub ${snap.failsafe.active ? 'txt-red' : ''}`}>
          {snap.failsafe.active ? 'FAIL-SAFE: all-red' : 'tick every 5 s'}
        </text>
        {/* Pi ↔ ESP32 serial link */}
        <line x1={piOut.x} y1={piOut.y} x2={espIn.x} y2={espIn.y} className={`wire serial${ackFailing ? ' broken' : ''}`} />
        <text
          x={L.vertical ? piOut.x + 12 : (piOut.x + espIn.x) / 2}
          y={L.vertical ? (piOut.y + espIn.y) / 2 + 4 : piOut.y - 13}
          textAnchor={L.vertical ? 'start' : 'middle'}
          className="wire-label"
        >
          USB serial {SERIAL.baud}
        </text>
        {snap.lastTxT !== null && <circle key={`tx${snap.lastTxT}`} cx={piOut.x} cy={piOut.y} r={5} className={`pulse tx ${dir}`} />}
        {snap.lastRxT !== null && !ackFailing && (
          <circle key={`rx${snap.lastRxT}`} cx={espIn.x} cy={espIn.y} r={5} className={`pulse rx ${dir}`} />
        )}
        {/* ESP32 */}
        <rect x={esp.x} y={esp.y} width={esp.w} height={esp.h} rx={12} className={`box esp${snap.esp32.watchdogTripped ? ' alarm' : ''}`} />
        <text x={esp.x + esp.w / 2} y={esp.y + 30} textAnchor="middle" className="box-title">
          ESP32
        </text>
        <text x={esp.x + esp.w / 2} y={esp.y + 48} textAnchor="middle" className="box-sub num">
          mask {snap.ledMask}
        </text>
        <text x={esp.x + esp.w / 2} y={esp.y + 68} textAnchor="middle" className={`box-sub ${snap.esp32.watchdogTripped ? 'txt-red' : ''}`}>
          {snap.esp32.watchdogTripped ? 'watchdog: all-red' : snap.ledMask === MASK_ALL_RED ? 'all-red' : 'applied'}
        </text>
        {/* ESP32 → heads */}
        {HEADS.map((h) => {
          const p = L.heads[h]
          const unused = h === 'North'
          const to = L.vertical ? { x: p.x, y: p.y - 34 } : { x: p.x - 14, y: p.y + 2 }
          const wire = L.vertical
            ? `M ${espOut.x} ${espOut.y} C ${espOut.x} ${espOut.y + 40}, ${to.x} ${to.y - 40}, ${to.x} ${to.y}`
            : `M ${espOut.x} ${espOut.y} C ${espOut.x + 30} ${espOut.y}, ${espOut.x + 30} ${to.y}, ${to.x} ${to.y}`
          const label = L.vertical ? { x: p.x, y: p.y + 58, anchor: 'middle' as const } : { x: p.x + 22, y: p.y - 4, anchor: 'start' as const }
          return (
            <g key={h} className={unused ? 'head unused' : 'head'}>
              <path d={wire} className="wire head-wire" />
              <HeadLamp x={p.x} y={p.y} aspect={leds[h]} />
              <text x={label.x} y={label.y} textAnchor={label.anchor} className="box-title">
                {h}
              </text>
              <text x={label.x} y={label.y + 16} textAnchor={label.anchor} className="box-sub">
                {unused ? (L.vertical ? 'no road' : 'no road · held red') : `${ARM_LABEL[HEAD_ARM[h]!]} arm`}
              </text>
            </g>
          )
        })}
      </svg>
    </section>
  )
}

function HeadLamp({ x, y, aspect }: { x: number; y: number; aspect: Aspect }) {
  return (
    <g>
      <rect x={x - 14} y={y - 34} width={28} height={74} rx={8} className="head-body" />
      {(['red', 'yellow', 'green'] as const).map((a, i) => (
        <circle key={a} cx={x} cy={y - 21 + i * 23} r={8} className={`led led-${a}${aspect === a ? ' lit' : ''}`} />
      ))}
    </g>
  )
}

// ---------- Status and triggers ----------

function Controls({ snap, sim, available }: { snap: HardwareSnapshot; sim: HardwareSim; available: Mode[] }) {
  const [arm, setArm] = useState<Arm>('south')
  return (
    <section className="card hw-controls" aria-label="Status and simulated events">
      <h2>Status</h2>
      <ul className="hw-status">
        <li>
          <span className={`dot ${snap.failsafe.active ? 'dot-red' : 'dot-green'}`} />
          <span>Fail-safe</span>
          <strong className={snap.failsafe.active ? 'txt-red' : undefined}>{snap.failsafe.active ? `ALL-RED · ${snap.failsafe.reason}` : 'Off'}</strong>
        </li>
        <li>
          <span className={`dot ${snap.esp32.acking ? 'dot-green' : 'dot-red'}`} data-testid="esp-chip" />
          <span>ESP32 link</span>
          <strong className={snap.esp32.acking ? undefined : 'txt-red'}>
            {snap.esp32.acking ? `Acknowledging (OK <mask> within ${SERIAL.ackTimeoutS} s)` : 'No acknowledgement'}
          </strong>
        </li>
        <li>
          <span className={`dot ${snap.esp32.watchdogTripped ? 'dot-red' : 'dot-muted'}`} />
          <span>ESP32 watchdog</span>
          <strong>{snap.esp32.watchdogTripped ? 'Tripped: LEDs all-red' : 'Armed (15 s)'}</strong>
        </li>
        <li>
          <span className={`dot ${ARMS.every((a) => snap.cameras[a].ok) ? 'dot-green' : 'dot-red'}`} />
          <span>Cameras</span>
          <strong>
            {ARMS.map((a) => `${ARM_LABEL[a]} ${snap.cameras[a].ok ? 'ok' : `lost (${snap.cameras[a].failures}/3)`}`).join(' · ')}
          </strong>
        </li>
        <li>
          <span className="dot dot-muted" />
          <span>Mode (this page)</span>
          <strong>
            {MODE_LABEL[snap.mode]}
            {snap.pendingMode ? ` → ${MODE_LABEL[snap.pendingMode]} after clearance` : ''}
          </strong>
        </li>
      </ul>

      <h2>Simulate</h2>
      <div className="hw-triggers">
        <button type="button" className="btn" onClick={() => sim.trigger({ type: 'esp32-stop-ack' })} disabled={!snap.esp32.acking}>
          ESP32 stops acknowledging
        </button>
        <div className="hw-cam-trigger">
          <label>
            <span className="visually-hidden">Camera arm</span>
            <select value={arm} onChange={(e) => setArm(e.target.value as Arm)}>
              {ARMS.map((a) => (
                <option key={a} value={a}>
                  {ARM_LABEL[a]}
                </option>
              ))}
            </select>
          </label>
          <button type="button" className="btn" onClick={() => sim.trigger({ type: 'camera-lost', arm })} disabled={!snap.cameras[arm].ok}>
            Camera feed lost
          </button>
        </div>
        <button type="button" className="btn" onClick={() => sim.trigger({ type: 'policy-error' })}>
          Policy/validation error
        </button>
        <div className="hw-modes" role="group" aria-label="Mode switch">
          {MODES.map((m) => (
            <button
              key={m}
              type="button"
              className="btn"
              disabled={!available.includes(m) || m === (snap.pendingMode ?? snap.mode)}
              onClick={() => sim.trigger({ type: 'mode-switch', mode: m })}
            >
              Switch to {m === 'round_robin' ? 'RR' : m.toUpperCase()}
            </button>
          ))}
        </div>
        <button type="button" className="btn btn-restore" onClick={() => sim.trigger({ type: 'restore' })}>
          Restore
        </button>
      </div>

      <fieldset className="hw-cadence">
        <legend>Frames to the ESP32</legend>
        {(
          [
            ['change', 'On every aspect change + 5 s keep-alive (proposed)'],
            ['tick', 'Once per 5 s control tick (as the PPO repo’s runner)'],
          ] as [PushCadence, string][]
        ).map(([c, label]) => (
          <label key={c}>
            <input type="radio" name="cadence" checked={snap.cadence === c} onChange={() => sim.setCadence(c)} />
            {label}
          </label>
        ))}
      </fieldset>
    </section>
  )
}

// ---------- Log ----------

function MessageLog({ entries }: { entries: LogEntry[] }) {
  return (
    <section className="card hw-log" aria-label="Message log">
      <div className="hw-log-head">
        <h2>Message log</h2>
        <span className="muted">newest first · clip time · frames exactly as the Pi writes them</span>
      </div>
      <ol className="hw-log-list">
        {entries.map((e) => (
          <li key={e.id} className={`log-${e.kind}`}>
            <span className="num log-t">{formatClipTime(e.t)}</span>
            <span className="log-from">{e.from}</span>
            <span className="log-text">
              {e.text}
              {e.proposed && <span className="proposed-tag">proposed</span>}
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

