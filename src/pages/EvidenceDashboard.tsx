import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Bar, BarChart, Legend, Tooltip, XAxis, YAxis } from 'recharts'
import { ArmBinsChart } from '../components/ArmBinsChart'
import { LiveProof } from '../components/LiveProof'
import { Minimizable } from '../components/Minimizable'
import { ChartCard } from '../components/charts'
import { AXIS, LEGEND, TOOLTIP } from '../components/chartStyle'
import { ClockControls, ClockScrub } from '../components/ClockControls'
import { UI_CONFIG, type ChartBinS } from '../config/ui'
import { binSeries, completedBins, meanUpTo, niceAxis, pointsUpTo, revealBins } from '../data/bins'
import { useClock, useEvidence, useMode, useNode } from '../data/hooks'
import { liveUi } from '../data'
import { ARM_LABEL, MODE_LABEL, MODE_SHORT, SIGNAL_LABEL } from '../data/labels'
import { cycleText } from '../data/modeText'
import { ARMS, formatClock } from '../data/signals'
import { MODES, type Evidence, type Mode, type ObservedController, type ObservedLqf } from '../data/types'

const int = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 })
const pct = (f: number) => Math.round(f * 100)

/**
 * Dashboard for recorded runs (static data source). Two strictly separate sections:
 * what our replay runs actually output on the Chennai footage (following the selected
 * mode), and the PPO repo's SUMO results, cited from their source files.
 */
export function EvidenceDashboard() {
  const { data: ev, error } = useEvidence()
  const { mode } = useMode()
  const { node } = useNode()

  return (
    <main className="page dashboard-page">
      <div className="page-head">
        <div className="page-title">
          <div className="dash-title-row">
            <h1>Performance Dashboard</h1>
            {mode && <span className="pill pill-accent">{MODE_LABEL[mode]}</span>}
          </div>
          <p>
            {node.id} · {node.name}
          </p>
        </div>
        <ClockControls />
      </div>
      {error && <p className="error-text">Could not load the recorded runs: {error}</p>}
      {!ev ? !error && <p className="muted">Loading recorded runs…</p> : <Body ev={ev} mode={mode ?? 'ppo'} />}
    </main>
  )
}

function Body({ ev, mode }: { ev: Evidence; mode: Mode }) {
  return (
    <>
      <Observed ev={ev} mode={mode} />
      {ev.simulation && !liveUi && <Simulation ev={ev} />}
    </>
  )
}

/** The observed block for one mode (LQF is null until its run exists). */
function controllerFor(ev: Evidence, m: Mode): ObservedController | ObservedLqf | null {
  const o = ev.observed
  return m === 'ppo' ? o.ppo : m === 'lqf' ? o.lqf : o.roundRobin
}

function Observed({ ev, mode }: { ev: Evidence; mode: Mode }) {
  const o = ev.observed
  const modes = MODES.filter((m) => controllerFor(ev, m))
  const c = controllerFor(ev, mode) ?? o.ppo
  const tracks = ARMS.reduce((n, a) => n + (o.perception[a].uniqueTracks ?? 0), 0)
  const shareRows = ARMS.flatMap((arm) =>
    modes.map((m) => {
      const s = controllerFor(ev, m)!.share[arm]
      return { label: `${ARM_LABEL[arm]} · ${MODE_SHORT[m]}`, green: pct(s.green), yellow: pct(s.yellow), red: 100 - pct(s.green) - pct(s.yellow) }
    }),
  )
  const interval = mode === 'lqf' ? ev.runInfo.lqfIntervalS : mode === 'ppo' ? ev.runInfo.decisionIntervalS : null
  const worstRed = ARMS.reduce((best, a) => (c.longestRed[a].s > c.longestRed[best].s ? a : best), ARMS[0])

  return (
    <section aria-labelledby="observed-h" className="evidence-section">
      <div className="section-head">
        <h2 id="observed-h">Key results · {MODE_LABEL[mode]}</h2>
      </div>

      <div className="kpi-grid">
        <Kpi
          label={mode === 'round_robin' ? 'Greens in the cycle' : mode === 'lqf' ? 'LQF checks' : 'PPO decisions'}
          value={int.format(c.decisions)}
          sub={interval ? `one every ${interval} s` : `${ev.cycle.cycleS} s cycle`}
        />
        <Kpi
          label="Signal switches"
          value={`${int.format(c.switchesPerH)} /h`}
          sub={`${c.switches} switches${c.extensions !== undefined ? `, ${c.extensions} extensions` : ''}`}
        />
        <ModeKpi ev={ev} mode={mode} />
        <Kpi
          label="Longest red"
          value={`${Math.round(c.longestRed[worstRed].s)} s`}
          sub={`${ARM_LABEL[worstRed]} road`}
          hero
        />
        <Kpi label="Vehicles tracked" value={int.format(tracks)} sub="across 3 cameras" hero />
      </div>

      <LiveProof />

      <LiveCharts ev={ev} mode={mode} />

      <div className="chart-grid">
        <Minimizable id="chart-share" title="Green, yellow and red time per road">
        <ChartCard title="Green, yellow and red time per road" sub="% of the clip">
          <BarChart data={shareRows} layout="vertical" margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
            <XAxis type="number" {...AXIS} domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v) => `${v}%`} />
            <YAxis type="category" dataKey="label" {...AXIS} width={96} />
            <Tooltip {...TOOLTIP} formatter={(v) => `${v}%`} />
            <Legend {...LEGEND} />
            {(['green', 'yellow', 'red'] as const).map((s) => (
              <Bar isAnimationActive={false} key={s} dataKey={s} name={SIGNAL_LABEL[s]} stackId="share" fill={`var(--sig-${s})`} stroke="var(--card)" strokeWidth={2} />
            ))}
          </BarChart>
        </ChartCard>
        </Minimizable>
        <Minimizable id="table-longest-red" title="Longest red per road">
          <LongestRedTable ev={ev} modes={modes} />
        </Minimizable>
      </div>

      <Minimizable id={`log-${mode}`} title="Decision log">
        {mode === 'ppo' ? <PpoLog c={o.ppo} /> : mode === 'lqf' && o.lqf ? <LqfLog c={o.lqf} /> : <RoundRobinNote ev={ev} />}
      </Minimizable>
    </section>
  )
}

function ModeKpi({ ev, mode }: { ev: Evidence; mode: Mode }) {
  const o = ev.observed
  if (mode === 'ppo') {
    const rules = Object.entries(o.ppo.governorRules ?? {})
    return (
      <Kpi
        label="Governor overrides"
        value={`${o.ppo.governorOverrides ?? 0} / ${o.ppo.decisions}`}
        sub={rules.length ? 'safety rule stepped in' : 'no override needed'}
        hero
      />
    )
  }
  if (mode === 'lqf' && o.lqf) {
    const wins = o.lqf.winnerArms
    const top = ARMS.reduce((best, a) => ((wins[a] ?? 0) > (wins[best] ?? 0) ? a : best), ARMS[0])
    return (
      <Kpi
        label="Longest queue, most often"
        value={`${ARM_LABEL[top]} ×${wins[top] ?? 0}`}
        sub={ARMS.map((a) => `${ARM_LABEL[a]} ${wins[a] ?? 0}`).join(' · ')}
      />
    )
  }
  return <Kpi label="Cycle" value={`${ev.cycle.cycleS} s`} sub="fixed, one road at a time" />
}

function Kpi({ label, value, sub, hero }: { label: string; value: string; sub: string; hero?: boolean }) {
  return (
    <Minimizable id={`kpi-${label}`} title={label}>
      <div className={`tile kpi${hero ? ' kpi-hero' : ''}`}>
        <span className="kpi-label">{label}</span>
        <span className="kpi-value num">{value}</span>
        <span className="kpi-sub muted">{sub}</span>
      </div>
    </Minimizable>
  )
}

/** Vehicles and queue per arm for the selected mode, growing with playback. */
function LiveCharts({ ev, mode }: { ev: Evidence; mode: Mode }) {
  const [binS, setBinS] = useState<ChartBinS>(UI_CONFIG.chartBinS)
  const [whole, setWhole] = useState(false)
  const snap = useClock()
  const clipS = ev.runInfo.clipS
  const series = useMemo(() => ev.series[mode] ?? [], [ev, mode])
  const vehicles = useMemo(() => binSeries(series, 'vehicles', binS, clipS), [series, binS, clipS])
  const queue = useMemo(() => binSeries(series, 'queueNormalised', binS, clipS), [series, binS, clipS])
  const visible = completedBins(whole ? null : snap.t, binS, vehicles.length)
  // New arrays only when a bin completes, so the memoised charts skip the clock ticks between.
  const shownVehicles = useMemo(() => revealBins(vehicles, visible), [vehicles, visible])
  const shownQueue = useMemo(() => revealBins(queue, visible), [queue, visible])
  // "Up to now": mean from 0:00 to the current clip time, recomputed only when a new 5 s series
  // point is reached (or after a seek), not on every clock tick.
  const reached = pointsUpTo(series, snap.t)
  const vehiclesNow = useMemo(() => meanUpTo(series, 'vehicles', reached), [series, reached])
  const queueNow = useMemo(() => meanUpTo(series, 'queueNormalised', reached), [series, reached])
  const vehiclesAxis = useMemo(() => niceAxis(vehicles), [vehicles])
  const queueAxis = useMemo(() => niceAxis(queue), [queue])

  return (
    <section aria-label="Per-arm charts" className="live-charts">
      <div className="live-charts-bar">
        <div role="group" aria-label="Bin size" className="segmented">
          {UI_CONFIG.chartBinOptions.map((b) => (
            <button key={b} type="button" className={binS === b ? 'on' : ''} aria-pressed={binS === b} onClick={() => setBinS(b)}>
              {b} s bins
            </button>
          ))}
        </div>
        <label className="toggle">
          <input type="checkbox" checked={whole} onChange={(e) => setWhole(e.target.checked)} />
          Show whole clip
        </label>
      </div>
      <ClockScrub />
      <div className="chart-grid">
        <Minimizable id="chart-vehicles" title="Vehicles per road">
          <ArmBinsChart
          title="Vehicles per road"
          sub={`average per ${binS} s`}
          yLabel="vehicles in view"
          bins={shownVehicles}
          visible={visible}
          upToNow={vehiclesNow}
          axis={vehiclesAxis}
          binS={binS}
          format={(v) => v.toFixed(1)}
          />
        </Minimizable>
        <Minimizable id="chart-queue" title="Queue per road">
          <ArmBinsChart
          title="Queue per road"
          sub={`average per ${binS} s`}
          yLabel="normalised queue"
          bins={shownQueue}
          visible={visible}
          upToNow={queueNow}
          axis={queueAxis}
          binS={binS}
          format={(v) => v.toFixed(2)}
          />
        </Minimizable>
      </div>
    </section>
  )
}

function LongestRedTable({ ev, modes }: { ev: Evidence; modes: Mode[] }) {
  return (
    <section className="card decisions compact-table">
      <div className="chart-head">
        <h2>Longest red per road</h2>
        <span className="muted">lower is better</span>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Arm</th>
              {modes.map((m) => (
                <th key={m} scope="col">
                  {MODE_LABEL[m]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ARMS.map((a) => {
              const best = Math.min(...modes.map((m) => Math.round(controllerFor(ev, m)!.longestRed[a].s)))
              return (
                <tr key={a}>
                  <th scope="row">{ARM_LABEL[a]}</th>
                  {modes.map((m) => {
                    const v = Math.round(controllerFor(ev, m)!.longestRed[a].s)
                    return (
                      <td key={m} className={`num${v === best ? ' cell-best' : ''}`}>
                        {v} s
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function PpoLog({ c }: { c: ObservedController }) {
  const log = c.decisionLog ?? []
  return (
    <section aria-label="PPO decision log" className="card decisions">
      <div className="chart-head">
        <h2>PPO decisions on the footage</h2>
        <span className="muted num">{log.length} decisions</span>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Clip time</th>
              <th scope="col">Model proposed</th>
              <th scope="col">Applied (after governor)</th>
              <th scope="col">Green arms</th>
              <th scope="col">Result</th>
              <th scope="col">Asked for</th>
            </tr>
          </thead>
          <tbody>
            {log.map((d) => (
              <tr key={d.t}>
                <td className="num">{formatClock(d.t)}</td>
                <td>{d.proposed}</td>
                <td>
                  {d.governed}
                  {d.override && <span className="pill override-pill">safety override</span>}
                </td>
                <td>{d.greenArms.map((a) => ARM_LABEL[a]).join(' + ')}</td>
                <td>{d.switch ? 'Switch (yellow + all-red)' : 'Extend green'}</td>
                <td className="num">{d.requestedDurationS} s</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function LqfLog({ c }: { c: ObservedLqf }) {
  return (
    <section aria-label="LQF decision log" className="card decisions">
      <div className="chart-head">
        <h2>Longest Queue First on the footage</h2>
        <span className="muted num">{c.decisionLog.length} checks</span>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Clip time</th>
              {ARMS.map((a) => (
                <th key={a} scope="col">
                  {ARM_LABEL[a]} queue
                </th>
              ))}
              <th scope="col">Longest</th>
              <th scope="col">Green arms</th>
              <th scope="col">Result</th>
            </tr>
          </thead>
          <tbody>
            {c.decisionLog.map((d) => (
              <tr key={d.t}>
                <td className="num">{formatClock(d.t)}</td>
                {ARMS.map((a) => (
                  <td key={a} className={`num${a === d.winnerArm ? ' cell-strong' : ''}`}>
                    {d.queues[a].toFixed(2)}
                  </td>
                ))}
                <td>
                  {ARM_LABEL[d.winnerArm]}
                </td>
                <td>{d.greenArms.map((a) => ARM_LABEL[a]).join(' + ')}</td>
                <td>{d.switch ? 'Switch (yellow + all-red)' : 'Extend green'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function RoundRobinNote({ ev }: { ev: Evidence }) {
  return (
    <section aria-label="Round-robin cycle" className="card decisions">
      <div className="chart-head">
        <h2>Round-robin cycle</h2>
      </div>
      <p className="muted">
        {cycleText(ev.cycle)}, one road at a time.
      </p>
    </section>
  )
}

const f1 = (n: number) => n.toFixed(1)
const f3 = (n: number) => n.toFixed(3)
const signed = (n: number, f = f1) => `${n > 0 ? '+' : ''}${f(n)}`

function ScenarioCell({ name }: { name: string }) {
  return <td>{name}</td>
}

function SimTable({ title, head, children }: { title: string; head: string[]; children: ReactNode }) {
  return (
    <section className="card decisions">
      <div className="chart-head">
        <h2>{title}</h2>
      </div>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {head.map((h) => (
                <th key={h} scope="col">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>{children}</tbody>
        </table>
      </div>
    </section>
  )
}

function Simulation({ ev }: { ev: Evidence }) {
  const s = ev.simulation!
  const rh = s.rushHour.rows
  const best = {
    queue: Math.min(...rh.map((r) => r.queue)),
    wait: Math.min(...rh.map((r) => r.wait)),
    throughput: Math.max(...rh.map((r) => r.throughput)),
    emergency: Math.min(...rh.map((r) => r.emergencyWait)),
  }
  const isPpo = (name: string) => /^ppo/i.test(name) && !/old/i.test(name)
  const cell = (on: boolean) => `num${on ? ' cell-best' : ''}`
  return (
    <section aria-labelledby="sim-h" className="evidence-section">
      <div className="section-head">
        <h2 id="sim-h">Simulation results (SUMO)</h2>
        <p className="muted">Best value in each column is highlighted.</p>
      </div>

      <SimTable title="Rush hour" head={['Controller', 'Queue ↓', 'Wait ↓', 'Throughput ↑', 'Emergency wait ↓']}>
        {rh.map((r) => (
          <tr key={r.controller} className={isPpo(r.controller) ? 'row-ppo' : ''}>
            <td>{r.controller.replace(/\s*\(.*\)\s*$/, '')}</td>
            <td className={cell(r.queue === best.queue)}>{f3(r.queue)}</td>
            <td className={cell(r.wait === best.wait)}>{f3(r.wait)}</td>
            <td className={cell(r.throughput === best.throughput)}>{f1(r.throughput)}</td>
            <td className={cell(r.emergencyWait === best.emergency)}>{f3(r.emergencyWait)}</td>
          </tr>
        ))}
      </SimTable>

      <SimTable title="Old vs new model" head={['Scenario', 'Throughput old → new', 'Change', 'Queue old → new', 'Wait old → new', 'Decision']}>
        {s.retrain.rows.map((r) => {
          const p = r.paired.throughput
          return (
            <tr key={r.scenario}>
              <ScenarioCell name={r.scenario} />
              <td className="num">
                {r.throughputOld !== null ? `${f1(r.throughputOld)} → ` : '— → '}
                <strong>{f1(r.throughputNew)}</strong>
              </td>
              <td className={cell(!!p && p.change > 0)}>{p ? signed(p.change) : '—'}</td>
              <td className="num">{r.queueOld !== null ? `${f3(r.queueOld)} → ${f3(r.queueNew)}` : f3(r.queueNew)}</td>
              <td className="num">{r.waitOld !== null ? `${f3(r.waitOld)} → ${f3(r.waitNew)}` : f3(r.waitNew)}</td>
              <td>{r.decision}</td>
            </tr>
          )
        })}
      </SimTable>

      <SimTable title="PPO vs Longest Queue First, every scenario" head={['Scenario', 'Throughput ↑ PPO vs LQF', 'Result', 'Queue ↓ PPO vs LQF']}>
        {s.crossScenario.rows.map((r) => (
          <tr key={r.playedOn}>
            <td>{r.playedOn}</td>
            <td className="num">
              <span className={r.ppoThroughput >= r.lqfThroughput ? 'hl' : ''}>{f1(r.ppoThroughput)}</span> vs {f1(r.lqfThroughput)}
            </td>
            <td>{r.throughputResult}</td>
            <td className="num">
              <span className={r.ppoQueueT <= r.lqfQueueT ? 'hl' : ''}>{f3(r.ppoQueueT)}</span> vs {f3(r.lqfQueueT)}
            </td>
          </tr>
        ))}
      </SimTable>

      <SimTable title="Measured in SUMO: PPO vs LQF" head={['Scenario', 'Halted ↓ PPO / LQF', 'Waiting to enter ↓ PPO / LQF', 'Time lost (s) ↓ PPO / LQF', 'Result']}>
        {s.groundTruth.rows.map((r) => (
          <tr key={r.scenario} className={r.ppoBetter ? 'row-ppo' : ''}>
            <ScenarioCell name={r.scenario} />
            <td className="num">
              <span className={r.ppo.halted.mean <= r.lqf.halted.mean ? 'hl' : ''}>{f1(r.ppo.halted.mean)}</span> / {f1(r.lqf.halted.mean)}
            </td>
            <td className="num">
              <span className={r.ppo.waitingToEnter.mean <= r.lqf.waitingToEnter.mean ? 'hl' : ''}>{f1(r.ppo.waitingToEnter.mean)}</span> /{' '}
              {f1(r.lqf.waitingToEnter.mean)}
            </td>
            <td className="num">
              <span className={r.ppo.timeLossS.mean <= r.lqf.timeLossS.mean ? 'hl' : ''}>{f1(r.ppo.timeLossS.mean)}</span> / {f1(r.lqf.timeLossS.mean)}
            </td>
            <td>{r.ppoBetter ? 'PPO better' : r.fewerHalted && r.lessTimeLost ? 'Mixed' : 'No clear win'}</td>
          </tr>
        ))}
      </SimTable>
    </section>
  )
}
