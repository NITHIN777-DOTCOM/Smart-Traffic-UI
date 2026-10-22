import { useEffect, useRef, useState } from 'react'
import { ClockControls, ClockScrub } from '../components/ClockControls'
import { ScenarioReference } from '../components/ScenarioReference'
import { DecisionCard } from '../components/junction/DecisionCard'
import { FeedCard } from '../components/junction/FeedCard'
import { RoadArm } from '../components/junction/RoadArm'
import { TrafficDebug, TrafficLayer } from '../components/junction/TrafficLayer'
import { TrafficEngine, type TrafficInputs } from '../components/junction/traffic'
import { clock } from '../data'
import { useClock, useDecision, useEvidence, useMode, useNode } from '../data/hooks'
import { ARM_LABEL, MODE_LABEL } from '../data/labels'
import { ARMS, junctionStateAt } from '../data/signals'
import type { Arm, Decision, Signal } from '../data/types'
import './junction.css'

/** Red arms keep collecting cars while they wait: one extra every few seconds. */
const QUEUE_GROWTH_S = 6
/** Keep a few cars visibly waiting at every red light. */
const MIN_RED_QUEUE = 2

/** Signals, queues and vehicle counts for the animation at clip time `t`, from the data. */
function trafficInputs(d: Decision | null, t: number): TrafficInputs {
  const out = {} as TrafficInputs
  const state = d ? junctionStateAt(d, t) : null
  for (const arm of ARMS) {
    const signal: Signal = state?.arms[arm].signal ?? 'red'
    const base = d?.queue[arm] ?? 3
    const grown = d && signal !== 'green' ? Math.floor(Math.max(0, t - d.t) / QUEUE_GROWTH_S) : 0
    out[arm] = {
      signal,
      targetQueue: signal === 'green' ? base : Math.max(MIN_RED_QUEUE, base + grown),
      targetCount: d?.vehicles[arm] ?? 3,
    }
  }
  return out
}

const SHOW_TRAFFIC_DEBUG = new URLSearchParams(window.location.search).has('debug')

const ARM_SENTENCE: Record<Signal, string> = {
  green: 'cars moving into the junction on a green signal',
  yellow: 'cars slowing for a yellow signal',
  red: 'cars queued at the stop line on a red signal',
}

export function JunctionPage() {
  const snap = useClock()
  const decision = useDecision()
  const { mode } = useMode()
  const { node, source } = useNode()
  const { data: evidence } = useEvidence()
  const assumedNote = mode === 'round_robin' && evidence ? evidence.runInfo.signalTimingLabel : undefined

  // Replay sources answer for any clip time, so the animation steps through time reproducibly;
  // a live source only has its latest decision.
  const decisionRef = useRef(decision)
  const sourceRef = useRef(source)
  useEffect(() => {
    decisionRef.current = decision
    sourceRef.current = source
  }, [decision, source])

  const [engine] = useState(
    () =>
      new TrafficEngine(clock, (t) => {
        const src = sourceRef.current
        return trafficInputs(src.decisionAt ? src.decisionAt(t) : decisionRef.current, t)
      }),
  )
  useEffect(() => {
    engine.start()
    // Debug only: lets the headless checks inspect the simulation.
    if (SHOW_TRAFFIC_DEBUG) Object.assign(window, { __traffic: engine, __clock: clock })
    return () => engine.stop()
  }, [engine])

  const state = decision ? junctionStateAt(decision, snap.t) : null

  const feed = (arm: Arm) =>
    state && (
      <FeedCard
        arm={arm}
        state={state.arms[arm]}
        clock={snap}
        duration={clock.duration}
        vehicles={decision?.vehicles[arm]}
      />
    )
  const road = (arm: Arm) => (
    <RoadArm
      arm={arm}
      signal={state?.arms[arm].signal ?? 'red'}
      description={`${ARM_LABEL[arm]} arm: ${ARM_SENTENCE[state?.arms[arm].signal ?? 'red']}`}
    />
  )

  return (
    <main className="page junction-page">
      <div className="page-head">
        <div className="page-title">
          <h1>Live Junction</h1>
          <p>
            {node.id} · {node.name} · each arm shows its camera feed, its signal and its traffic
          </p>
        </div>
        <div className="junction-controls">
          <span className="pill pill-accent mode-pill">
            {mode ? `${MODE_LABEL[mode]} mode` : 'Loading…'}
          </span>
          {evidence && <span className="pill">Recorded run · open loop</span>}
          <ClockControls />
        </div>
      </div>

      <ClockScrub label="Seek all feeds" />
      {SHOW_TRAFFIC_DEBUG && <TrafficDebug engine={engine} />}

      <div className="junction-scroll">
        <div className="junction-grid">
          <div className="cell cell-feed align-end">{feed('west')}</div>
          <div className="north-footpath">
            <svg width="44" height="44" viewBox="0 0 44 44" role="img" aria-label="Compass: north is up">
              <circle cx="22" cy="22" r="20" fill="none" stroke="var(--border)" strokeWidth="2" />
              <path d="M22 6 L28 24 L22 20 L16 24 Z" fill="var(--accent)" />
              <text x="22" y="40" textAnchor="middle" fontSize="9" fill="var(--muted)">
                N
              </text>
            </svg>
            <span className="eyebrow">No road on this side</span>
            <span>T-junction · 3 arms</span>
          </div>
          <div className="cell cell-feed align-end">{feed('east')}</div>

          {road('west')}
          <div className="intersection" aria-hidden="true">
            <div className="sidewalk-strip" />
            <div className="intersection-road">
              <span>JUNCTION</span>
            </div>
            <div className="intersection-bottom">
              <div className="sidewalk-strip" />
              <div className="intersection-stem" />
              <div className="sidewalk-strip" />
            </div>
          </div>
          {road('east')}

          <div className="cell">{decision && state && <DecisionCard decision={decision} state={state} mode={mode} note={assumedNote} />}</div>
          {road('south')}
          <div className="cell">{feed('south')}</div>
          <TrafficLayer engine={engine} />
        </div>
      </div>

      <ScenarioReference />
    </main>
  )
}

