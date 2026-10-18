import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { Link } from 'react-router-dom'
import { ClockControls } from '../components/ClockControls'
import { useClock, useDecision, useEvidence, useMode, useNode } from '../data/hooks'
import { ARM_LABEL, MODE_LABEL } from '../data/labels'
import { NodeProvider } from '../data/NodeProvider'
import { networkLinks, nodeTitle, useNetwork, type Network, type NodeDef } from '../data/nodes'
import { junctionStateAt } from '../data/signals'
import type { Arm, Signal } from '../data/types'
import './network.css'

/** Map geometry (SVG user units). One grid cell of nodes.json = CELL_W x CELL_H. */
const CELL_W = 380
const CELL_H = 300
const ROAD = 64
const HALF = ROAD / 2
const ARM_LEN = 118
const DIR: Record<Arm, [number, number]> = { west: [-1, 0], east: [1, 0], south: [0, 1] }

const center = (n: NodeDef) => ({ cx: CELL_W / 2 + n.position.x * CELL_W, cy: 120 + n.position.y * CELL_H })

export function NetworkPage() {
  const { network, error } = useNetwork()
  const [planned, setPlanned] = useState<NodeDef | null>(null)

  return (
    <main className="page network-page">
      <div className="page-head">
        <div className="page-title">
          <h1>Network</h1>
          <p>{network ? `${network.name}: select a live junction to open it` : 'Loading the junction network…'}</p>
        </div>
        <ClockControls />
      </div>
      {error && <p className="error-text">Could not load the network: {error}</p>}
      {network && (
        <>
          <NetworkMap network={network} onPlanned={setPlanned} />
          {planned && <PlannedPanel node={planned} onClose={() => setPlanned(null)} />}
          <NodeCards network={network} onPlanned={setPlanned} />
        </>
      )}
    </main>
  )
}

function NetworkMap({ network, onPlanned }: { network: Network; onPlanned: (n: NodeDef) => void }) {
  const cols = Math.max(...network.nodes.map((n) => n.position.x)) + 1
  const rows = Math.max(...network.nodes.map((n) => n.position.y)) + 1
  const width = cols * CELL_W
  const height = (rows - 1) * CELL_H + 340
  const links = networkLinks(network)
  const box = useRef<HTMLElement>(null)
  const home = network.nodes.find((n) => n.id === network.defaultNode) ?? network.nodes[0]

  // When the map pans (phones), start with the default live junction in view.
  useEffect(() => {
    const el = box.current
    if (!el || el.scrollWidth <= el.clientWidth) return
    const frac = center(home).cx / width
    el.scrollLeft = Math.max(0, frac * el.scrollWidth - el.clientWidth / 2)
  }, [home, width])

  return (
    <section ref={box} className="card network-map" aria-label={`${network.name} map`}>
      <p className="muted map-hint">Swipe sideways to pan the map; the junctions are also listed below.</p>
      <svg viewBox={`0 0 ${width} ${height}`} role="group" aria-label="Junction network, top-down">
        {/* Roads between neighbours first, nodes on top. */}
        {links.map((l) => {
          const a = center(l.a)
          const b = center(l.b)
          const horizontal = a.cy === b.cy
          const x = Math.min(a.cx, b.cx)
          const y = Math.min(a.cy, b.cy)
          const mx = (a.cx + b.cx) / 2
          const my = (a.cy + b.cy) / 2
          return (
            <g key={`${l.a.id}-${l.b.id}`} className="net-link">
              <rect
                x={horizontal ? x : x - HALF}
                y={horizontal ? y - HALF : y}
                width={horizontal ? Math.abs(b.cx - a.cx) : ROAD}
                height={horizontal ? ROAD : Math.abs(b.cy - a.cy)}
                className="net-road"
              />
              <line x1={a.cx} y1={a.cy} x2={b.cx} y2={b.cy} className="net-lane" />
              <line x1={a.cx} y1={a.cy} x2={b.cx} y2={b.cy} className="net-pulse" />
              <text x={mx} y={my + 120} textAnchor="middle" className="net-link-label">
                <tspan x={mx}>Neighbour data sharing — design only</tspan>
                <tspan x={mx} dy="16">
                  (paper §7), not implemented
                </tspan>
              </text>
              <title>{network.links.label}</title>
            </g>
          )
        })}
        {network.nodes.map((n) =>
          n.status === 'live' && n.dataDir ? (
            <NodeProvider key={n.id} node={n}>
              <LiveNodeGlyph />
            </NodeProvider>
          ) : (
            <PlannedNodeGlyph key={n.id} node={n} onOpen={() => onPlanned(n)} />
          ),
        )}
      </svg>
    </section>
  )
}

const LAMPS: Signal[] = ['red', 'yellow', 'green']

/** A three-lamp head drawn horizontally at (x, y); only the active lamp is lit. */
function MapSignal({ x, y, signal, label }: { x: number; y: number; signal: Signal; label: string }) {
  return (
    <g role="img" aria-label={`${label} signal ${signal}`}>
      <rect x={x} y={y} width={44} height={16} rx={8} className="net-head" />
      {LAMPS.map((s, i) => (
        <circle key={s} cx={x + 9 + i * 13} cy={y + 8} r={5} className={`net-lamp net-lamp-${s}${s === signal ? ' lit' : ''}`} />
      ))}
    </g>
  )
}

/** Where each arm's head and label sit around the junction box. */
const ARM_PLACE: Record<Arm, { head: [number, number]; label: [number, number]; anchor: 'start' | 'end' }> = {
  west: { head: [-HALF - 50, -HALF - 22], label: [-HALF - 8, -HALF - 30], anchor: 'end' },
  east: { head: [HALF + 6, -HALF - 22], label: [HALF + 8, -HALF - 30], anchor: 'start' },
  south: { head: [HALF + 8, HALF + 26], label: [HALF + 8, HALF + 62], anchor: 'start' },
}

/** The live junction, drawn from its own data source and the shared clock. */
function LiveNodeGlyph() {
  const { node } = useNode()
  const { mode } = useMode()
  const { data: evidence } = useEvidence()
  const decision = useDecision()
  const snap = useClock()
  const state = decision ? junctionStateAt(decision, snap.t) : null
  const { cx, cy } = center(node)
  const arms = node.arms
  const label = `${node.id}, ${node.name}: live${evidence ? ' (recorded replay)' : ''}, ${mode ? MODE_LABEL[mode] : 'loading'}. Open Live Junction.`

  return (
    <Link to={`/node/${node.id}/live`} className="net-node-link" aria-label={label}>
      <rect x={cx - 175} y={cy - 104} width={350} height={300} rx={18} className="net-focus" />
      {arms.map((a) => {
        if (DIR[a][1] === 0) return null // west/east run along the corridor road
        return <rect key={a} x={cx - HALF} y={cy + HALF} width={ROAD} height={ARM_LEN} className="net-road" />
      })}
      <rect x={cx - HALF} y={cy - HALF} width={ROAD} height={ROAD} className="net-box" />
      {arms.map((a) => {
        const [dx, dy] = DIR[a]
        // Stop line across the arm's entry to the junction box.
        return dy === 0 ? (
          <line key={a} x1={cx + dx * HALF} y1={cy - HALF} x2={cx + dx * HALF} y2={cy + HALF} className="net-stop" />
        ) : (
          <line key={a} x1={cx - HALF} y1={cy + HALF} x2={cx + HALF} y2={cy + HALF} className="net-stop" />
        )
      })}
      <text x={cx} y={cy - 84} textAnchor="middle" className="net-node-title">
        {nodeTitle(node)}
      </text>
      {arms.map((a) => {
        const p = ARM_PLACE[a]
        const signal = state?.arms[a].signal ?? 'red'
        const v = decision?.vehicles[a]
        return (
          <g key={a}>
            <MapSignal x={cx + p.head[0]} y={cy + p.head[1]} signal={signal} label={ARM_LABEL[a]} />
            <text x={cx + p.label[0]} y={cy + p.label[1]} textAnchor={p.anchor} className="net-arm-label">
              {ARM_LABEL[a]}
              {v !== undefined ? ` · ${Math.round(v)} in view` : ''}
            </text>
          </g>
        )
      })}
      <text x={cx} y={cy + HALF + ARM_LEN + 30} textAnchor="middle" className="net-mode">
        {mode ? MODE_LABEL[mode] : 'Loading…'}
        {evidence ? ' · recorded replay' : ''}
      </text>
    </Link>
  )
}

function PlannedNodeGlyph({ node, onOpen }: { node: NodeDef; onOpen: () => void }) {
  const { cx, cy } = center(node)
  const onKey = (e: KeyboardEvent<SVGGElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onOpen()
    }
  }
  return (
    <g
      role="button"
      tabIndex={0}
      className="net-planned"
      aria-label={`${node.id}: planned, not deployed. Show details.`}
      onClick={onOpen}
      onKeyDown={onKey}
    >
      <rect x={cx - 58} y={cy - 58} width={116} height={116} rx={14} className="net-planned-box" />
      <text x={cx} y={cy + 6} textAnchor="middle" className="net-planned-id">
        {node.id}
      </text>
      <text x={cx} y={cy + 84} textAnchor="middle" className="net-planned-label">
        Planned — not deployed
      </text>
    </g>
  )
}

/** Empty state for a planned node: no cameras, no data, no traffic shown. */
function PlannedPanel({ node, onClose }: { node: NodeDef; onClose: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => heading.current?.focus(), [node])
  return (
    <section className="card planned-panel" aria-labelledby="planned-h">
      <h2 id="planned-h" ref={heading} tabIndex={-1}>
        {node.id} · Planned — not deployed
      </h2>
      <p className="muted">
        {node.description}. This junction has no cameras or data yet, so there is nothing to replay or chart.
      </p>
      <button type="button" className="btn" onClick={onClose}>
        Close
      </button>
    </section>
  )
}

/** The same nodes as readable cards (and the easiest way in on a phone). */
function NodeCards({ network, onPlanned }: { network: Network; onPlanned: (n: NodeDef) => void }) {
  return (
    <ul className="node-cards" aria-label="Junctions">
      {network.nodes.map((n) => (
        <li key={n.id} className={`card node-card${n.status === 'planned' ? ' planned' : ''}`}>
          <div className="node-card-head">
            <h2>{nodeTitle(n)}</h2>
            <span className={`pill ${n.status === 'live' ? 'pill-accent' : 'planned-pill'}`}>
              {n.status === 'live' ? 'Live' : 'Planned — not deployed'}
            </span>
          </div>
          <p className="muted">{n.description}</p>
          <p className="muted node-links-text">
            {n.neighbours.map((nb) => `${ARM_LABEL[nb.viaArm]} arm → ${nb.id}`).join(' · ')}
          </p>
          {n.status === 'live' && n.dataDir ? (
            <div className="node-card-actions">
              <Link className="btn" to={`/node/${n.id}/live`}>
                Live Junction
              </Link>
              <Link className="btn" to={`/node/${n.id}/control`}>
                Control
              </Link>
              <Link className="btn" to={`/node/${n.id}/dashboard`}>
                Dashboard
              </Link>
            </div>
          ) : (
            <button type="button" className="btn" onClick={() => onPlanned(n)}>
              Details
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}
