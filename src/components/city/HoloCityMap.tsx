import { memo, useId } from 'react'
import type { MapLayout } from '../../data/nodes'
import { cityGeometry } from './cityGeometry'

/**
 * The holographic city (map.json): dark green-black base, dense thin streets, a river, glowing
 * main roads and warm city lights. The one renderer for the network page and the page
 * backgrounds; it draws a static picture (no animation), so it costs nothing after first paint.
 */
export const HoloCityMap = memo(function HoloCityMap({ map, className }: { map: MapLayout; className?: string }) {
  const g = cityGeometry(map)
  const glow = useId()
  const [x0, y0, w, h] = map.viewBox
  return (
    <svg className={`holo-city ${className ?? ''}`} viewBox={`${x0} ${y0} ${w} ${h}`} aria-hidden="true" preserveAspectRatio="xMidYMid slice">
      <defs>
        <filter id={glow} x="-5%" y="-5%" width="110%" height="110%">
          <feGaussianBlur stdDeviation="3.5" />
        </filter>
      </defs>
      <rect x={x0} y={y0} width={w} height={h} className="holo-base" />
      <path d={g.streets} className="holo-streets" />
      <path d={g.river} className="holo-river-edge" strokeWidth={map.river.width + 3} />
      <path d={g.river} className="holo-river" strokeWidth={map.river.width} />
      <g filter={`url(#${glow})`}>
        {g.mainRoads.map((r) => (
          <path key={r.id} d={r.d} className="holo-road-glow" strokeWidth={r.width * 4} />
        ))}
      </g>
      {g.mainRoads.map((r) => (
        <path key={r.id} d={r.d} className="holo-road" strokeWidth={r.width} />
      ))}
      {g.lights.map((l) => (
        <path key={`${l.color}${l.size}`} d={l.d} stroke={l.color} strokeWidth={l.size} className="holo-lights" />
      ))}
    </svg>
  )
})
