import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { Link } from 'react-router-dom'
import { ClockControls } from '../components/ClockControls'
import { useEvidence, useMode, useNode } from '../data/hooks'
import { ARM_LABEL, MODE_LABEL } from '../data/labels'
import { NodeProvider } from '../data/NodeProvider'
import { networkLinks, nodeTitle, useMapLayout, useNetwork, type MapLayout, type Network, type NodeDef } from '../data/nodes'
import './network.css'

const pathOf = (pts: [number, number][]) => pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x} ${y}`).join(' ')

export function NetworkPage() {
  const { network, error } = useNetwork()
  const { map, error: mapError } = useMapLayout()
  const [planned, setPlanned] = useState<NodeDef | null>(null)

  return (
    <main className="page network-page">
      <div className="page-head">
        <div className="page-title">
          <h1>Network</h1>
          <p>{network ? `${network.name}: select the current intersection to open it` : 'Loading the junction network…'}</p>
        </div>
        <ClockControls />
      </div>
      {(error || mapError) && <p className="error-text">Could not load the network: {error ?? mapError}</p>}
      {network && map && (
        <>
          <CityMap network={network} map={map} onPlanned={setPlanned} />
          {planned && <PlannedPanel node={planned} onClose={() => setPlanned(null)} />}
          <NodeCards network={network} onPlanned={setPlanned} />
        </>
      )}
    </main>
  )
}

/** GTA-minimap-style illustrative city: dark base, blocks, a park, a lake, roads, and the junction pins. */
function CityMap({ network, map, onPlanned }: { network: Network; map: MapLayout; onPlanned: (n: NodeDef) => void }) {
  const [x0, y0, w, h] = map.viewBox
  const pin = new Map(map.pins.map((p) => [p.node, p]))
  const links = networkLinks(network).filter((l) => pin.has(l.a.id) && pin.has(l.b.id))
  const box = useRef<HTMLElement>(null)
  const home = pin.get(network.defaultNode)

  // When the map pans (phones), start with the current intersection in view.
  useEffect(() => {
    const el = box.current
    if (!el || !home || el.scrollWidth <= el.clientWidth) return
    el.scrollLeft = Math.max(0, ((home.x - x0) / w) * el.scrollWidth - el.clientWidth / 2)
  }, [home, x0, w])

  return (
    <section ref={box} className="card network-map city-map" aria-label={`${network.name}: ${map.label}`}>
      <p className="muted map-hint">Swipe sideways to pan the map; the junctions are also listed below.</p>
      <svg viewBox={`${x0} ${y0} ${w} ${h}`} role="group" aria-label={`${map.label} of the junction network`}>
        <rect x={x0} y={y0} width={w} height={h} className="city-base" />
        {map.blocks.map(([x, y, bw, bh], i) => (
          <rect key={i} x={x} y={y} width={bw} height={bh} rx={6} className={`city-block${i % 3 === 1 ? ' alt' : ''}`} />
        ))}
        {map.parks.map((p) => (
          <path key={p.id} d={p.path} className="city-park" />
        ))}
        {map.water.map((p) => (
          <path key={p.id} d={p.path} className="city-water" />
        ))}
        {map.roads.map((r, i) => (
          <path key={i} d={pathOf(r.points)} className={`city-road ${r.class}`} strokeWidth={r.width} />
        ))}
        {map.roads
          .filter((r) => r.class === 'arterial')
          .map((r, i) => (
            <path key={`c${i}`} d={pathOf(r.points)} className="city-centreline" />
          ))}
        {links.map((l) => {
          const a = pin.get(l.a.id)!
          const b = pin.get(l.b.id)!
          return (
            <g key={`${l.a.id}-${l.b.id}`} className="net-link">
              <title>{network.links.label}</title>
              <line x1={a.x} y1={a.y - 26} x2={b.x} y2={b.y - 26} className="city-link" />
              <line x1={a.x} y1={a.y - 26} x2={b.x} y2={b.y - 26} className="net-pulse" />
              <text x={(a.x + b.x) / 2} y={(a.y + b.y) / 2 + 42} textAnchor="middle" className="city-link-label">
                <tspan x={(a.x + b.x) / 2}>Neighbour data sharing — design only</tspan>
                <tspan x={(a.x + b.x) / 2} dy="16">
                  (paper §7), not implemented
                </tspan>
              </text>
            </g>
          )
        })}
        {network.nodes.map((n) => {
          const p = pin.get(n.id)
          if (!p) return null
          return n.status === 'live' && n.dataDir ? (
            <NodeProvider key={n.id} node={n}>
              <LivePin x={p.x} y={p.y} />
            </NodeProvider>
          ) : (
            <PlannedPin key={n.id} node={n} x={p.x} y={p.y} onOpen={() => onPlanned(n)} />
          )
        })}
        {map.compass && (
          <g className="city-compass" aria-hidden="true">
            <circle cx={map.compass.x} cy={map.compass.y} r={22} />
            <path d={`M${map.compass.x} ${map.compass.y - 15} l6 18 -6 -4 -6 4 Z`} />
            <text x={map.compass.x} y={map.compass.y + 17} textAnchor="middle">
              N
            </text>
          </g>
        )}
        <text x={x0 + 16} y={y0 + h - 16} className="city-label">
          {map.label}
        </text>
      </svg>
    </section>
  )
}

/** The live junction: a pulsing pin; clicking it opens its Live Junction page. */
function LivePin({ x, y }: { x: number; y: number }) {
  const { node } = useNode()
  const { mode } = useMode()
  const { data: evidence } = useEvidence()
  const status = `${mode ? MODE_LABEL[mode] : 'Loading…'}${evidence ? ' · recorded replay' : ''}`
  return (
    <Link
      to={`/node/${node.id}/live`}
      className="net-node-link city-pin live"
      aria-label={`Current intersection ${node.id}, ${node.name}: ${status}. Open Live Junction.`}
    >
      <circle cx={x} cy={y} r={44} className="net-focus" />
      <circle cx={x} cy={y} r={12} className="pin-pulse" />
      <circle cx={x} cy={y} r={12} className="pin-pulse late" />
      <circle cx={x} cy={y} r={10} className="pin-dot" />
      <g transform={`translate(${x} ${y - 52})`}>
        <rect x={-118} y={-30} width={236} height={46} rx={10} className="pin-tag" />
        <text y={-11} textAnchor="middle" className="pin-title">
          Current intersection · {node.id}
        </text>
        <text y={7} textAnchor="middle" className="pin-sub">
          {status}
        </text>
      </g>
    </Link>
  )
}

function PlannedPin({ node, x, y, onOpen }: { node: NodeDef; x: number; y: number; onOpen: () => void }) {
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
      className="net-planned city-pin"
      aria-label={`${nodeTitle(node)}: planned, not deployed. Show details.`}
      onClick={onOpen}
      onKeyDown={onKey}
    >
      <circle cx={x} cy={y} r={30} className="net-focus" />
      <circle cx={x} cy={y} r={9} className="pin-planned" />
      <text x={x} y={y + 34} textAnchor="middle" className="pin-planned-id">
        {node.id}
      </text>
      <text x={x} y={y + 52} textAnchor="middle" className="pin-planned-label">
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
