import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ClockControls } from '../components/ClockControls'
import { HoloCityMap } from '../components/city/HoloCityMap'
import { cityGeometry } from '../components/city/cityGeometry'
import '../components/city/city.css'
import { useEvidence, useMode, useNode } from '../data/hooks'
import { LINK_ARM_LABEL, MODE_LABEL } from '../data/labels'
import { NodeProvider } from '../data/NodeProvider'
import { networkLinks, nodeTitle, useMapLayout, useNetwork, type MapLayout, type Network, type NodeDef } from '../data/nodes'
import './network.css'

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

type Anchors = Record<string, { x: number; y: number }>

/** Neighbour links run beside their road (map units to one side), so the road glow doesn't hide them. */
const LINK_LIFT = 22

/** Perpendicular offset for a link: north of an east-west link, east of a north-south one. */
function linkOffset(a: { x: number; y: number }, b: { x: number; y: number }): [number, number] {
  const len = Math.hypot(b.x - a.x, b.y - a.y) || 1
  const nx = Math.abs(b.y - a.y) / len
  const ny = -Math.abs(b.x - a.x) / len
  return [nx * LINK_LIFT, ny * LINK_LIFT]
}
/** Where the "Current intersection" tag sits relative to its beacon (px, upright overlay). */
const TAG_DX = 150
const TAG_DY = 112

/**
 * The holographic city tilted in 3D, with the junction beacons on it. The map and the marks
 * on the ground (links, beacon rings, road pulses) are tilted; the tags and buttons stay upright,
 * placed where the browser projects their anchor points (measured, so they follow any layout).
 */
function CityMap({ network, map, onPlanned }: { network: Network; map: MapLayout; onPlanned: (n: NodeDef) => void }) {
  const [x0, y0, w, h] = map.viewBox
  const geo = cityGeometry(map)
  const pin = new Map(map.pins.map((p) => [p.node, p]))
  const links = networkLinks(network).filter((l) => pin.has(l.a.id) && pin.has(l.b.id))
  const box = useRef<HTMLElement>(null)
  const stage = useRef<HTMLDivElement>(null)
  const [anchors, setAnchors] = useState<Anchors>({})
  const panned = useRef(false)

  useEffect(() => {
    const el = stage.current
    if (!el) return
    const measure = () => {
      const s = el.getBoundingClientRect()
      const out: Anchors = {}
      el.querySelectorAll<SVGElement>('[data-anchor]').forEach((a) => {
        const r = a.getBoundingClientRect()
        out[a.dataset.anchor!] = { x: r.left + r.width / 2 - s.left, y: r.top + r.height / 2 - s.top }
      })
      setAnchors(out)
    }
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [map, network])

  // When the map pans (phones), start with the current intersection in view.
  const home = anchors[network.defaultNode]
  useEffect(() => {
    const el = box.current
    if (!el || !home || panned.current || el.scrollWidth <= el.clientWidth) return
    panned.current = true
    // Centre between the beacon and its tag (which sits up and to the left of it).
    el.scrollLeft = Math.max(0, home.x - TAG_DX / 2 - el.clientWidth / 2)
  }, [home])

  const liveNode = network.nodes.find((n) => n.id === network.defaultNode && n.status === 'live' && n.dataDir)

  return (
    <section ref={box} className="card network-map holo-map" aria-label={`${network.name}: ${map.label}`}>
      <p className="muted map-hint">Swipe sideways to pan the map; the junctions are also listed below.</p>
      <div ref={stage} className="holo-stage">
        <div className="holo-tilt">
          <HoloCityMap map={map} />
          <svg className="holo-marks" viewBox={`${x0} ${y0} ${w} ${h}`} preserveAspectRatio="xMidYMid slice" aria-hidden="true">
            {geo.mainRoads.map((r, i) => (
              <path key={r.id} d={r.d} className="holo-pulse" style={{ animationDelay: `${-i * 2.3}s` }} />
            ))}
            {links.map((l) => {
              const a = pin.get(l.a.id)!
              const b = pin.get(l.b.id)!
              const [ox, oy] = linkOffset(a, b)
              return (
                <g key={`${l.a.id}-${l.b.id}`}>
                  <line x1={a.x + ox} y1={a.y + oy} x2={b.x + ox} y2={b.y + oy} className="holo-link" />
                  <circle cx={(a.x + b.x) / 2 + ox} cy={(a.y + b.y) / 2 + oy} r={1} className="holo-anchor" data-anchor={`${l.a.id}-${l.b.id}`} />
                </g>
              )
            })}
            {map.pins.map((p) => {
              const live = p.node === liveNode?.id
              return (
                <g key={p.node} className={live ? 'beacon-ground live' : 'beacon-ground'}>
                  {live && <circle cx={p.x} cy={p.y} r={16} className="beacon-ring" />}
                  {live && <circle cx={p.x} cy={p.y} r={16} className="beacon-ring late" />}
                  <circle cx={p.x} cy={p.y} r={live ? 9 : 6} className="beacon-base" />
                  <circle cx={p.x} cy={p.y} r={1} className="holo-anchor" data-anchor={p.node} />
                </g>
              )
            })}
          </svg>
        </div>

        <svg className="holo-leaders" aria-hidden="true">
          {home && liveNode && <line x1={home.x - TAG_DX} y1={home.y - TAG_DY} x2={home.x} y2={home.y - 6} className="holo-leader" />}
        </svg>

        {network.nodes.map((n) => {
          const a = anchors[n.id]
          if (!a) return null
          if (n.id === liveNode?.id) {
            return (
              <NodeProvider key={n.id} node={n}>
                <LiveBeacon x={a.x} y={a.y} />
              </NodeProvider>
            )
          }
          return <PlannedBeacon key={n.id} node={n} x={a.x} y={a.y} onOpen={() => onPlanned(n)} />
        })}

        {links.map((l) => {
          const a = anchors[`${l.a.id}-${l.b.id}`]
          // Above an east-west link; beside (to the right of) a north-south one.
          const pa = pin.get(l.a.id)!
          const pb = pin.get(l.b.id)!
          const vertical = Math.abs(pb.y - pa.y) > Math.abs(pb.x - pa.x)
          return (
            a && (
              <p
                key={`${l.a.id}-${l.b.id}`}
                className={`holo-link-label${vertical ? ' beside' : ''}`}
                style={vertical ? { left: a.x + 18, top: a.y - 20 } : { left: a.x, top: a.y - 54 }}
                title={network.links.label}
              >
                Neighbour data sharing — design only (paper §7), not implemented
              </p>
            )
          )
        })}

        <span className="holo-map-label">{map.label}</span>
      </div>
    </section>
  )
}

/**
 * The live junction: a large pulsing amber beacon and the "Current intersection" tag on a
 * leader line. The tag is the keyboard path in; the beacon is a mouse shortcut to the same page.
 */
function LiveBeacon({ x, y }: { x: number; y: number }) {
  const { node } = useNode()
  const { mode } = useMode()
  const { data: evidence } = useEvidence()
  const status = `${mode ? MODE_LABEL[mode] : 'Loading…'}${evidence ? ' · recorded replay' : ''}`
  const to = `/node/${node.id}/live`
  return (
    <>
      <Link to={to} className="beacon live" style={{ left: x, top: y }} tabIndex={-1} aria-hidden="true">
        <span className="beacon-halo" />
        <span className="beacon-halo late" />
        <span className="beacon-core" />
      </Link>
      <Link
        to={to}
        className="holo-tag"
        style={{ left: x - TAG_DX, top: y - TAG_DY }}
        aria-label={`Current intersection ${node.id}, ${node.name}: ${status}. Open Live Junction.`}
      >
        <span className="holo-tag-title">Current intersection · {node.id}</span>
        <span className="holo-tag-sub">{status}</span>
      </Link>
    </>
  )
}

function PlannedBeacon({ node, x, y, onOpen }: { node: NodeDef; x: number; y: number; onOpen: () => void }) {
  return (
    <>
      <span className="beacon planned" style={{ left: x, top: y }} onClick={onOpen} aria-hidden="true">
        <span className="beacon-core" />
      </span>
      <button
        type="button"
        className="holo-planned"
        style={{ left: x, top: y + 16 }}
        aria-label={`${nodeTitle(node)}: planned, not deployed. Show details.`}
        onClick={onOpen}
      >
        <span className="holo-planned-id">{node.id}</span>
        <span>Planned — not deployed</span>
      </button>
    </>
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
            {n.neighbours.map((nb) => `${LINK_ARM_LABEL[nb.viaArm]} arm → ${nb.id}`).join(' · ')}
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
