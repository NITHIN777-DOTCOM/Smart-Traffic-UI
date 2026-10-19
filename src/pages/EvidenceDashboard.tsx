import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { Bar, BarChart, Legend, Tooltip, XAxis, YAxis } from 'recharts'
import { ArmBinsChart } from '../components/ArmBinsChart'
import { ChartCard } from '../components/charts'
import { AXIS, LEGEND, TOOLTIP } from '../components/chartStyle'
import { ClockControls, ClockScrub } from '../components/ClockControls'
import { UI_CONFIG, type ChartBinS } from '../config/ui'
import { binSeries, completedBins, meanUpTo, niceAxis, pointsUpTo, revealBins } from '../data/bins'
import { useClock, useEvidence, useMode, useNode } from '../data/hooks'
import { ARM_LABEL, MODE_LABEL, MODE_SHORT, SIGNAL_LABEL } from '../data/labels'
import { cycleText } from '../data/modeText'
import { ARMS, formatClock } from '../data/signals'
import { MODES, type Ci, type Evidence, type Mode, type ObservedController, type ObservedLqf } from '../data/types'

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
            {mode && <span className="pill pill-accent">Currently replaying: {MODE_LABEL[mode]}</span>}
          </div>
          <p>
            {node.id} · {node.name}: recorded footage, replayed through the PPO repo&apos;s perception and each controller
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
  const { runInfo: info } = ev
  return (
    <>
      <section aria-label="Model used" className="card model-line">
        <div className="model-text">
          <span>
            <strong>Model:</strong> {info.modelDisplay}
          </span>
          <span className="muted model-meta">
            {info.deployment ? `${info.deployment.scenario} entry of ${info.deployment.manifest} · ` : ''}
            reward {info.rewardLabel} · PPO repo <span className="num">{info.ppoCommit.slice(0, 7)}</span> · governor{' '}
            {info.governor} · legal mask {info.legalMask} · untrained inputs {info.untrainedInputs} · camera calibration{' '}
            {info.calibration}
          </span>
          {info.cadenceNote && <span className="muted model-meta">{info.cadenceNote}</span>}
        </div>
        {info.provisional && <span className="provisional-badge">{info.provisionalLabel}</span>}
      </section>
      <Observed ev={ev} mode={mode} />
      <Simulation ev={ev} />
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
        <h2 id="observed-h">
          {o.label} · {MODE_LABEL[mode]}
        </h2>
        <p className="muted">{o.note}</p>
      </div>

      <div className="kpi-grid">
        <Kpi
          label={mode === 'round_robin' ? 'Greens in the cycle' : mode === 'lqf' ? 'LQF checks' : 'PPO decisions'}
          value={int.format(c.decisions)}
          sub={interval ? `one every ${interval} s over ${formatClock(c.durationS)}` : `${cycleText(ev.cycle)}`}
        />
        <Kpi
          label="Signal switches"
          value={`${int.format(c.switchesPerH)} /h`}
          sub={`${c.switches} switches${c.extensions !== undefined ? `, ${c.extensions} extensions` : ''} over ${formatClock(c.durationS)}`}
        />
        <ModeKpi ev={ev} mode={mode} />
        <Kpi
          label="Longest red"
          value={`${Math.round(c.longestRed[worstRed].s)} s`}
          sub={`${ARM_LABEL[worstRed]}${c.longestRed[worstRed].censored ? ', runs into the clip edge' : ''} · per arm below`}
        />
        <Kpi label="Vehicles tracked" value={int.format(tracks)} sub="unique track IDs, 3 feeds (same footage for every mode)" />
      </div>

      <LiveCharts ev={ev} mode={mode} />

      <div className="chart-grid">
        <ChartCard title="Signal time share per arm" sub={`${modes.map((m) => MODE_SHORT[m]).join(' / ')} · % of the clip`}>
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
        <LongestRedTable ev={ev} modes={modes} />
      </div>

      {mode === 'ppo' && <PpoLog c={o.ppo} />}
      {mode === 'lqf' && o.lqf && <LqfLog c={o.lqf} />}
      {mode === 'round_robin' && <RoundRobinNote c={o.roundRobin} ev={ev} />}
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
        sub={rules.length ? rules.map(([r, n]) => `${r.replace(/_/g, ' ')} ×${n}`).join(', ') : 'no rule fired'}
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
        sub={`${ARMS.map((a) => `${ARM_LABEL[a]} ${wins[a] ?? 0}`).join(' · ')} · ${o.lqf.ties} ties · no model, no governor`}
      />
    )
  }
  return <Kpi label="Cycle" value={`${ev.cycle.cycleS} s`} sub={ev.cycle.label} />
}

function Kpi({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="tile kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value num">{value}</span>
      <span className="kpi-sub muted">{sub}</span>
    </div>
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
        <span className="muted live-charts-hint">
          {whole ? 'Every bin of the clip.' : `Drawn up to ${formatClock(visible * binS)}; a bin appears when its ${binS} s window completes.`}
        </span>
      </div>
      <ClockScrub />
      <div className="chart-grid">
        <ArmBinsChart
          title="Vehicles in view per arm"
          sub={`${MODE_LABEL[mode]} run · detections per frame, mean per ${binS} s bin`}
          yLabel="vehicles in view"
          bins={shownVehicles}
          visible={visible}
          upToNow={vehiclesNow}
          axis={vehiclesAxis}
          binS={binS}
          format={(v) => v.toFixed(1)}
        />
        <ArmBinsChart
          title="Queue estimate per arm (normalised, uncalibrated)"
          sub={`${MODE_LABEL[mode]} run · StateExtractor queue, mean per ${binS} s bin`}
          yLabel="normalised queue"
          bins={shownQueue}
          visible={visible}
          upToNow={queueNow}
          axis={queueAxis}
          binS={binS}
          format={(v) => v.toFixed(2)}
        />
      </div>
    </section>
  )
}

function LongestRedTable({ ev, modes }: { ev: Evidence; modes: Mode[] }) {
  return (
    <section className="card decisions compact-table">
      <div className="chart-head">
        <h2>Longest red per arm</h2>
        <span className="muted">unbroken red, seconds</span>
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
            {ARMS.map((a) => (
              <tr key={a}>
                <th scope="row">{ARM_LABEL[a]}</th>
                {modes.map((m) => {
                  const r = controllerFor(ev, m)!.longestRed[a]
                  return (
                    <td key={m} className="num">
                      {Math.round(r.s)} s
                      {r.from !== null && r.to !== null && (
                        <span className="muted">
                          {' '}
                          ({formatClock(r.from)}–{formatClock(r.to)}
                          {r.censored ? ', clip edge' : ''})
                        </span>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {ev.observed.lqf && <p className="muted note">{ev.observed.lqf.caveat}</p>}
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
              <th scope="col">Asked for (logged)</th>
            </tr>
          </thead>
          <tbody>
            {log.map((d) => (
              <tr key={d.t}>
                <td className="num">{formatClock(d.t)}</td>
                <td>{d.proposed}</td>
                <td>
                  {d.governed}
                  {d.override && <span className="muted"> · override{d.rule ? ` (${d.rule.replace(/_/g, ' ')})` : ''}</span>}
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
        <span className="muted num">
          {c.decisionLog.length} checks · PPO repo&apos;s movement-group LQF agrees on {c.repoLqfAgrees}
        </span>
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
                  {d.tieRule.startsWith('tie') && <span className="muted"> · {d.tieRule}</span>}
                </td>
                <td>{d.greenArms.map((a) => ARM_LABEL[a]).join(' + ')}</td>
                <td>{d.switch ? 'Switch (yellow + all-red)' : 'Extend green'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted note">
        Queues are the StateExtractor estimate per arm (normalised, uncalibrated). {c.caveat}
      </p>
    </section>
  )
}

function RoundRobinNote({ c, ev }: { c: ObservedController; ev: Evidence }) {
  return (
    <section aria-label="Round-robin cycle" className="card decisions">
      <div className="chart-head">
        <h2>Round-robin cycle</h2>
        <span className="pill assumed-pill">{ev.cycle.label}</span>
      </div>
      <p className="muted">
        {cycleText(ev.cycle)}, one arm at a time: {c.decisions} greens and {c.switches} switches over{' '}
        {formatClock(c.durationS)}. Perception ran on the same footage so the counts above exist for this mode too.
      </p>
    </section>
  )
}

const f1 = (n: number) => n.toFixed(1)
const f3 = (n: number) => n.toFixed(3)
const ciText = (ci: [number, number] | null) => (ci ? ` (${f1(ci[0])}–${f1(ci[1])})` : '')
const ciOf = (c: Ci, f = f1) => `${f(c.mean)}${c.lo !== null && c.hi !== null ? ` (${f(c.lo)}–${f(c.hi)})` : ''}`
const signed = (n: number, f = f1) => `${n > 0 ? '+' : ''}${f(n)}`

/** Scenario name, tagged when its model was trained on the high-demand reward. */
function ScenarioCell({ name, highDemand }: { name: string; highDemand?: boolean }) {
  return (
    <td>
      {name}
      {highDemand && (
        <span className="pill demand-pill" title="configs/reward_high_demand.yaml (queue_scale 2.5)">
          high-demand reward
        </span>
      )}
    </td>
  )
}

function SimTable({ title, sub, head, children, foot }: { title: string; sub?: string; head: string[]; children: ReactNode; foot?: ReactNode }) {
  return (
    <section className="card decisions">
      <div className="chart-head">
        <h2>{title}</h2>
      </div>
      {sub && <p className="muted note">{sub}</p>}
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
      {foot && <p className="muted note">{foot}</p>}
    </section>
  )
}

function Simulation({ ev }: { ev: Evidence }) {
  const s = ev.simulation
  const commit = s.ppoRepoCommit.slice(0, 7)
  const episodes = s.protocol.trainSeedCount * s.protocol.evalSeedCount
  return (
    <section aria-labelledby="sim-h" className="evidence-section">
      <div className="section-head">
        <h2 id="sim-h">{s.label}</h2>
        <p className="muted">{s.note}</p>
        <p className="refined-note">{s.refinedNote}</p>
        {s.governorNote && (
          <p className="muted">
            {s.governorNote.text} <span className="source">Source: {s.governorNote.source}</span>
          </p>
        )}
      </div>

      <section aria-label="Findings" className="card claims">
        <ul>
          {s.claims.map((c) => (
            <li key={c.text}>
              {c.text} <span className="muted source">Source: {c.source}</span>
            </li>
          ))}
        </ul>
      </section>

      <SimTable
        title={s.rushHour.title}
        sub={`rush_hour demand. Throughput intervals are 95% bootstrap CIs over ${episodes} episodes.`}
        foot="Emergency vehicles exist only in SUMO: the camera path has no emergency-vehicle detection."
        head={['Controller', 'Queue ↓', 'Wait ↓', 'Throughput ↑ (95% CI)', 'Emergency wait ↓', 'Source']}
      >
        {s.rushHour.rows.map((r) => (
          <tr key={r.controller}>
            <td>{r.controller}</td>
            <td className="num">{f3(r.queue)}</td>
            <td className="num">{f3(r.wait)}</td>
            <td className="num">
              {f1(r.throughput)}
              {ciText(r.throughputCi)}
            </td>
            <td className="num">{f3(r.emergencyWait)}</td>
            <td className="muted cell-wrap">{r.source}</td>
          </tr>
        ))}
      </SimTable>

      <SimTable
        title={s.retrain.title}
        sub={`Old = the previous curriculum checkpoints (old reward); new = the aligned-reward models, mean of ${s.protocol.trainSeedCount} training seeds. Paired change: same training and evaluation seed, 95% CI.`}
        head={['Scenario', 'Throughput old → new (95% CI)', 'Paired throughput change', 'Queue old → new', 'Wait old → new', 'Decision', 'Source']}
      >
        {s.retrain.rows.map((r) => {
          const p = r.paired.throughput
          return (
            <tr key={r.scenario}>
              <ScenarioCell name={r.scenario} highDemand={r.highDemand} />
              <td className="num">
                {r.throughputOld !== null ? `${f1(r.throughputOld)}${ciText(r.throughputOldCi)} → ` : 'no old model → '}
                {f1(r.throughputNew)}
                {ciText(r.throughputNewCi)}
              </td>
              <td className="num">{p ? `${signed(p.change)} (${signed(p.ci[0])} to ${signed(p.ci[1])})` : '—'}</td>
              <td className="num">{r.queueOld !== null ? `${f3(r.queueOld)} → ${f3(r.queueNew)}` : f3(r.queueNew)}</td>
              <td className="num">{r.waitOld !== null ? `${f3(r.waitOld)} → ${f3(r.waitNew)}` : f3(r.waitNew)}</td>
              <td>{r.decision}</td>
              <td className="muted cell-wrap">{r.source}</td>
            </tr>
          )
        })}
      </SimTable>

      <SimTable
        title={s.crossScenario.title}
        sub={`${s.crossScenario.model}, played on every scenario. ${s.crossScenario.note}`}
        head={['Played on', 'Throughput ↑ PPO vs LQF', 'Throughput', 'Queue (time-avg) ↓ PPO vs LQF', 'Source']}
      >
        {s.crossScenario.rows.map((r) => (
          <tr key={r.playedOn}>
            <td>{r.playedOn}</td>
            <td className="num">
              {f1(r.ppoThroughput)} vs {f1(r.lqfThroughput)}
            </td>
            <td>{r.throughputResult}</td>
            <td className="num">
              {f3(r.ppoQueueT)} vs {f3(r.lqfQueueT)}
            </td>
            <td className="muted cell-wrap">{r.source}</td>
          </tr>
        ))}
      </SimTable>

      <SimTable
        title={s.groundTruth.title}
        sub="Measured by SUMO itself (per-second summary and per-vehicle tripinfo, unfinished trips included), not by the benchmark's per-decision averages. Means with 95% CIs."
        head={['Scenario', 'Halted vehicles ↓ PPO / LQF', 'Waiting to enter ↓ PPO / LQF', 'Time lost per vehicle (s) ↓ PPO / LQF', 'Result', 'Source']}
        foot={s.groundTruth.rule}
      >
        {s.groundTruth.rows.map((r) => (
          <tr key={r.scenario}>
            <ScenarioCell name={r.scenario} highDemand={r.highDemand} />
            <td className="num">
              {ciOf(r.ppo.halted)} / {ciOf(r.lqf.halted)}
            </td>
            <td className="num">
              {ciOf(r.ppo.waitingToEnter)} / {ciOf(r.lqf.waitingToEnter)}
            </td>
            <td className="num">
              {ciOf(r.ppo.timeLossS)} / {ciOf(r.lqf.timeLossS)}
            </td>
            <td>
              {r.ppoBetter
                ? 'Fewer halted, less time lost (halted + waiting also lower)'
                : r.fewerHalted && r.lessTimeLost
                  ? 'Mixed: more vehicles waiting to enter'
                  : !r.fewerHalted
                    ? 'Halted vehicles not lower (CIs overlap)'
                    : 'Time lost not lower'}
            </td>
            <td className="muted cell-wrap">{r.source}</td>
          </tr>
        ))}
      </SimTable>

      <p className="muted note">
        All numbers: PPO repo commit <span className="num">{commit}</span>. These SUMO results come from the PPO repo&apos;s own
        evaluation ({s.protocol.trainSeedCount} training seeds per model); the replay above uses one of those models,{' '}
        {ev.runInfo.modelFile}, on recorded footage.
      </p>
    </section>
  )
}
