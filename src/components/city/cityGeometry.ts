import type { MapLayout } from '../../data/nodes'
import { between, mulberry32 } from '../../lib/rng'

/**
 * Turns map.json into SVG path data for the holographic city. Streets and lights are generated
 * from the seeds in the file, so the same file always draws the same city. Built once per map
 * and shared by every view that draws it.
 */
export interface CityGeometry {
  streets: string
  river: string
  mainRoads: { id: string; width: number; d: string }[]
  /** City lights grouped by colour and size: each group is one path of round dots. */
  lights: { color: string; size: number; d: string }[]
}

type Pt = [number, number]

const LIGHT_COLORS = ['#ffd27a', '#ffb45c', '#fff1c8'] as const
const LIGHT_SIZES = [1.3, 1.9, 2.6] as const
/** Thin streets keep this far from a T-junction pin, so it stays a T. */
const PIN_CLEARANCE = 26

export const pathOf = (pts: Pt[]) =>
  pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('')

/** Distance from point p to segment ab. */
function segDist(p: Pt, a: Pt, b: Pt): number {
  const dx = b[0] - a[0]
  const dy = b[1] - a[1]
  const len2 = dx * dx + dy * dy || 1
  const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2))
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)
}

const lineDist = (p: Pt, line: Pt[]) => {
  let d = Infinity
  for (let i = 1; i < line.length; i++) d = Math.min(d, segDist(p, line[i - 1], line[i]))
  return d
}

const cache = new WeakMap<MapLayout, CityGeometry>()

export function cityGeometry(map: MapLayout): CityGeometry {
  const hit = cache.get(map)
  if (hit) return hit
  const [x0, y0, w, h] = map.viewBox
  const { seed, spacing, jitter, warp, keep, diagonal } = map.streets
  const rng = mulberry32(seed)
  const river = map.river.points
  const riverClear = map.river.width / 2 + 3
  const tPins = map.pins.filter((p) => p.shape === 'T-junction').map((p): Pt => [p.x, p.y])

  // Jittered lattice bent by a smooth warp field, so streets curve and blocks differ in size.
  const nx = Math.ceil(w / spacing) + 2
  const ny = Math.ceil(h / spacing) + 2
  const ph = [between(rng, 0, 6.3), between(rng, 0, 6.3), between(rng, 0, 6.3), between(rng, 0, 6.3)]
  const node: Pt[][] = []
  for (let i = 0; i < nx; i++) {
    node.push([])
    for (let j = 0; j < ny; j++) {
      const bx = x0 + (i - 1) * spacing
      const by = y0 + (j - 1) * spacing
      const wx = warp * Math.sin(by / 160 + ph[0]) + warp * 0.6 * Math.sin((bx + by) / 230 + ph[1])
      const wy = warp * Math.sin(bx / 190 + ph[2]) + warp * 0.6 * Math.sin((bx - by) / 210 + ph[3])
      node[i].push([
        bx + wx + (rng() - 0.5) * spacing * jitter,
        by + wy + (rng() - 0.5) * spacing * jitter,
      ])
    }
  }

  const edges: [Pt, Pt][] = []
  const tryEdge = (a: Pt, b: Pt) => {
    const mid: Pt = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
    if ([a, b, mid].some((p) => lineDist(p, river) < riverClear)) return
    if (tPins.some((p) => segDist(p, a, b) < PIN_CLEARANCE)) return
    edges.push([a, b])
  }
  for (let i = 0; i < nx; i++) {
    for (let j = 0; j < ny; j++) {
      // Every random draw happens whether or not the edge is kept, so editing the river or the
      // pins does not reshuffle the rest of the city.
      const right = rng() < keep
      const down = rng() < keep
      const diag = rng() < diagonal
      if (right && i + 1 < nx) tryEdge(node[i][j], node[i + 1][j])
      if (down && j + 1 < ny) tryEdge(node[i][j], node[i][j + 1])
      if (diag && i + 1 < nx && j + 1 < ny) tryEdge(node[i][j], node[i + 1][j + 1])
    }
  }
  const streets = edges.map(([a, b]) => `M${a[0].toFixed(1)} ${a[1].toFixed(1)}L${b[0].toFixed(1)} ${b[1].toFixed(1)}`).join('')

  // Lights: mostly along streets, a fifth along the main roads (busier, brighter).
  const lrng = mulberry32(map.lights.seed)
  const groups = new Map<string, string[]>()
  const roads = map.mainRoads.map((r) => r.points)
  const inView = (p: Pt) => p[0] > x0 - 10 && p[0] < x0 + w + 10 && p[1] > y0 - 10 && p[1] < y0 + h + 10
  for (let placed = 0, tries = 0; placed < map.lights.count && tries < map.lights.count * 3; tries++) {
    let a: Pt
    let b: Pt
    if (lrng() < 0.2 && roads.length) {
      const road = roads[Math.floor(lrng() * roads.length)]
      const k = Math.floor(lrng() * (road.length - 1))
      ;[a, b] = [road[k], road[k + 1]]
    } else {
      ;[a, b] = edges[Math.floor(lrng() * edges.length)]
    }
    const t = lrng()
    const off = (lrng() - 0.5) * 7
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1
    const p: Pt = [
      a[0] + (b[0] - a[0]) * t - ((b[1] - a[1]) / len) * off,
      a[1] + (b[1] - a[1]) * t + ((b[0] - a[0]) / len) * off,
    ]
    const color = LIGHT_COLORS[Math.floor(lrng() * LIGHT_COLORS.length)]
    const size = LIGHT_SIZES[Math.min(2, Math.floor(lrng() ** 2 * 3))]
    if (!inView(p) || lineDist(p, river) < riverClear - 3) continue
    const key = `${color}|${size}`
    if (!groups.has(key)) groups.set(key, [])
    groups.get(key)!.push(`M${p[0].toFixed(1)} ${p[1].toFixed(1)}h0`)
    placed++
  }
  const lights = [...groups].map(([key, ds]) => {
    const [color, size] = key.split('|')
    return { color, size: Number(size), d: ds.join('') }
  })

  const out: CityGeometry = {
    streets,
    river: pathOf(river),
    mainRoads: map.mainRoads.map((r) => ({ id: r.id, width: r.width, d: pathOf(r.points) })),
    lights,
  }
  cache.set(map, out)
  return out
}
