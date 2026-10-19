import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { TrafficEngine } from './traffic'
import { VehicleShape } from './VehicleShape'

/**
 * The one drawing layer for all traffic: an SVG over the whole junction grid, so vehicles
 * drive from an arm through the box into another arm without changing parents. React renders
 * only when vehicles appear or leave; every frame just moves them (transform attributes).
 * The geometry is measured from the road elements underneath.
 */
export function TrafficLayer({ engine }: { engine: TrafficEngine }) {
  const svgRef = useRef<SVGSVGElement>(null)
  const nodes = useRef(new Map<number, SVGGElement>())
  const roster = useSyncExternalStore(engine.subscribeRoster, engine.getRoster)

  useEffect(() => {
    const grid = svgRef.current?.parentElement
    if (!grid) return
    const measure = () => {
      const box = grid.querySelector('.intersection-road')?.getBoundingClientRect()
      const south = grid.querySelector('.road-south')?.getBoundingClientRect()
      if (!box || !south) return
      const g = grid.getBoundingClientRect()
      engine.setGeometry({
        width: g.width,
        height: g.height,
        x0: box.left - g.left,
        x1: box.right - g.left,
        y0: box.top - g.top,
        sx0: south.left - g.left,
        stemBottom: south.top - g.top,
      })
    }
    const ro = new ResizeObserver(measure)
    ro.observe(grid)
    measure()
    return () => ro.disconnect()
  }, [engine])

  useLayoutEffect(() => {
    const draw = () =>
      engine.forEachPose((id, x, y, angle, braking) => {
        const el = nodes.current.get(id)
        if (!el) return
        el.setAttribute('transform', `translate(${x} ${y}) rotate(${angle})`)
        if (braking !== el.classList.contains('braking')) el.classList.toggle('braking', braking)
      })
    draw() // vehicles added this render get their place before the browser paints
    return engine.subscribeFrame(draw)
  }, [engine, roster])

  return (
    <svg ref={svgRef} className="traffic-layer" aria-hidden="true">
      {roster.map((v) => (
        <g
          key={v.id}
          className="veh"
          ref={(el) => {
            if (el) nodes.current.set(v.id, el)
            else nodes.current.delete(v.id)
          }}
        >
          <VehicleShape kind={v.kind} color={v.color} />
        </g>
      ))}
    </svg>
  )
}

/** Hidden debug control (`?debug` in the URL): the seed, a reshuffle button and live stats. */
export function TrafficDebug({ engine }: { engine: TrafficEngine }) {
  const [, setTick] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), 500)
    return () => clearInterval(id)
  }, [])
  return (
    <div className="traffic-debug" data-testid="traffic-debug">
      <span>
        seed <b className="num">{engine.seed}</b> · <span className="num" data-vehicles={engine.count}>{engine.count}</span>{' '}
        vehicles · <span className="num" data-fps={engine.fps}>{engine.fps}</span> fps
      </span>
      <button type="button" className="btn" onClick={() => engine.reshuffle()}>
        Reshuffle traffic
      </button>
    </div>
  )
}
