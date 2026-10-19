import { memo } from 'react'
import { VEHICLES, type VehicleKind } from './vehicles'

const GLASS = '#1b2228'
const LAMP = 'var(--sig-yellow)'

/**
 * One vehicle drawn centred on (0, 0) and facing +x. Brake lights are `.brake` shapes; the
 * layer turns them red with a class, so this never re-renders during the animation.
 */
export const VehicleShape = memo(function VehicleShape({ kind, color }: { kind: VehicleKind; color: string }) {
  const { len: l, width: w } = VEHICLES[kind]
  const x0 = -l / 2
  const y0 = -w / 2
  switch (kind) {
    case 'car':
      return (
        <>
          <rect x={x0} y={y0} width={l} height={w} rx={8} fill={color} />
          <rect x={x0 + l * 0.58} y={y0 + 3} width={l * 0.17} height={w - 6} rx={3} fill={GLASS} />
          <rect x={x0 + l * 0.14} y={y0 + 3} width={l * 0.12} height={w - 6} rx={3} fill={GLASS} />
          <rect x={x0 + l - 3} y={y0 + 2} width={2.5} height={5} rx={1} fill={LAMP} opacity={0.8} />
          <rect x={x0 + l - 3} y={-y0 - 7} width={2.5} height={5} rx={1} fill={LAMP} opacity={0.8} />
          <rect className="brake" x={x0 + 0.5} y={y0 + 2} width={3} height={6} rx={1} />
          <rect className="brake" x={x0 + 0.5} y={-y0 - 8} width={3} height={6} rx={1} />
        </>
      )
    case 'auto':
      // Three-wheeler: narrow nose, black canvas roof over the cabin.
      return (
        <>
          <path d={`M${x0 + 2} ${y0} H${x0 + l - 12} Q${x0 + l} ${-w * 0.2} ${x0 + l} 0 Q${x0 + l} ${w * 0.2} ${x0 + l - 12} ${-y0} H${x0 + 2} Q${x0} ${-y0} ${x0} ${-y0 - 2} V${y0 + 2} Q${x0} ${y0} ${x0 + 2} ${y0} Z`} fill={color} />
          <rect x={x0 + 4} y={y0 + 3} width={l * 0.5} height={w - 6} rx={3} fill="#262626" />
          <rect x={x0 + l * 0.66} y={y0 + 3} width={4} height={w - 6} rx={1.5} fill={GLASS} />
          <circle cx={x0 + l - 2.5} cy={0} r={1.8} fill={LAMP} opacity={0.85} />
          <rect className="brake" x={x0} y={y0 + 2} width={2.5} height={4} rx={1} />
          <rect className="brake" x={x0} y={-y0 - 6} width={2.5} height={4} rx={1} />
        </>
      )
    case 'bike':
    case 'scooter': {
      const scooter = kind === 'scooter'
      return (
        <>
          <rect x={x0} y={-1.5} width={l} height={3} rx={1.5} fill="#2a2a2a" />
          <rect x={x0 + l * 0.18} y={y0 + (scooter ? 1 : 2)} width={l * (scooter ? 0.62 : 0.5)} height={w - (scooter ? 2 : 4)} rx={3} fill={color} />
          <rect x={x0 + l * 0.72} y={y0 - 1} width={2} height={w + 2} rx={1} fill="#4a4a4a" />
          <circle cx={x0 + l * 0.4} cy={0} r={w * 0.38} fill="#3b3b3b" />
          <circle cx={x0 + l - 1.5} cy={0} r={1.4} fill={LAMP} opacity={0.85} />
          <rect className="brake" x={x0} y={-1.5} width={2} height={3} rx={0.8} />
        </>
      )
    }
    case 'bus':
      // City bus: red body, cream roof band, no text or logo.
      return (
        <>
          <rect x={x0} y={y0} width={l} height={w} rx={5} fill={color} />
          <rect x={x0 + 4} y={y0 + 4} width={l - 10} height={w - 8} rx={3} fill="#efe3c4" />
          <rect x={x0 + l * 0.2} y={y0 + 6} width={l * 0.1} height={w - 12} rx={2} fill="#d9cba8" />
          <rect x={x0 + l * 0.55} y={y0 + 6} width={l * 0.1} height={w - 12} rx={2} fill="#d9cba8" />
          <rect x={x0 + l - 6} y={y0 + 2} width={5} height={w - 4} rx={2} fill={GLASS} />
          <rect x={x0 + l - 2} y={y0 + 2} width={1.8} height={5} rx={0.8} fill={LAMP} opacity={0.8} />
          <rect x={x0 + l - 2} y={-y0 - 7} width={1.8} height={5} rx={0.8} fill={LAMP} opacity={0.8} />
          <rect className="brake" x={x0} y={y0 + 2} width={2.5} height={6} rx={1} />
          <rect className="brake" x={x0} y={-y0 - 8} width={2.5} height={6} rx={1} />
        </>
      )
    case 'lorry':
      // Cab at the front, open load bed behind.
      return (
        <>
          <rect x={x0} y={y0} width={l * 0.76} height={w} rx={2} fill="#6b5a45" />
          <rect x={x0 + 3} y={y0 + 3} width={l * 0.76 - 6} height={w - 6} rx={1.5} fill="#87725a" />
          <rect x={x0 + l * 0.78} y={y0 + 1} width={l * 0.22} height={w - 2} rx={5} fill={color} />
          <rect x={x0 + l * 0.9} y={y0 + 3} width={l * 0.06} height={w - 8} rx={2} fill={GLASS} />
          <rect x={x0 + l - 2} y={y0 + 3} width={1.8} height={5} rx={0.8} fill={LAMP} opacity={0.8} />
          <rect x={x0 + l - 2} y={-y0 - 8} width={1.8} height={5} rx={0.8} fill={LAMP} opacity={0.8} />
          <rect className="brake" x={x0} y={y0 + 2} width={2.5} height={6} rx={1} />
          <rect className="brake" x={x0} y={-y0 - 8} width={2.5} height={6} rx={1} />
        </>
      )
  }
})
