import type { Arm } from '../../data/types'

/**
 * Movements through the T-junction (India keeps left). Each incoming vehicle picks one
 * when it spawns:
 *   West:  straight → East, right → South
 *   East:  straight → West, left  → South
 *   South: left → West,     right → East
 * A movement may enter the box only while its origin arm is green. The green arms come from
 * the data (each decision's `arms`, from the phase → green-arms mapping), which gives:
 *   NS-through / NS-protected → South        → South left, South right
 *   EW-through                → West + East  → West straight, West right, East straight, East left
 *   EW-protected              → West         → West straight, West right
 * Round robin greens one arm at a time, so it allows that arm's movements only.
 */
export type Turn = 'straight' | 'left' | 'right'

export interface Movement {
  id: string
  from: Arm
  to: Arm
  turn: Turn
}

export const MOVEMENTS: readonly Movement[] = [
  { id: 'west-straight', from: 'west', to: 'east', turn: 'straight' },
  { id: 'west-right', from: 'west', to: 'south', turn: 'right' },
  { id: 'east-straight', from: 'east', to: 'west', turn: 'straight' },
  { id: 'east-left', from: 'east', to: 'south', turn: 'left' },
  { id: 'south-left', from: 'south', to: 'west', turn: 'left' },
  { id: 'south-right', from: 'south', to: 'east', turn: 'right' },
]

/** Movements allowed while `greenArms` are green. */
export function allowedMovements(greenArms: readonly Arm[]): Movement[] {
  return MOVEMENTS.filter((m) => greenArms.includes(m.from))
}

export interface Point {
  x: number
  y: number
}

/**
 * Junction geometry in px, relative to the shared drawing layer. The box is the square
 * where the arms meet; `stemBottom` is where the south road starts below it.
 */
export interface Geometry {
  width: number
  height: number
  /** Box (junction road) left/right edges and top edge. */
  x0: number
  x1: number
  y0: number
  /** Left edge of the south road. */
  sx0: number
  stemBottom: number
}

/** Road width 200 px: lane centres 50 px from either edge. */
const LANE = 50
/** Routes start and end this far beyond the visible ends, so vehicles drive in and out of view. */
export const OFFSCREEN = 180

/** Lane-centre point and heading where each arm's incoming lane meets the box, and its outgoing lane leaves it. */
function ends(g: Geometry) {
  const top = g.y0 + LANE
  const bottom = g.y0 + 200 - LANE
  const southIn = g.sx0 + LANE
  const southOut = g.sx0 + 200 - LANE
  return {
    entry: {
      west: { p: { x: g.x0, y: top }, dir: { x: 1, y: 0 }, far: { x: -OFFSCREEN, y: top } },
      east: { p: { x: g.x1, y: bottom }, dir: { x: -1, y: 0 }, far: { x: g.width + OFFSCREEN, y: bottom } },
      south: { p: { x: southIn, y: g.stemBottom }, dir: { x: 0, y: -1 }, far: { x: southIn, y: g.height + OFFSCREEN } },
    },
    exit: {
      west: { p: { x: g.x0, y: bottom }, dir: { x: -1, y: 0 }, far: { x: -OFFSCREEN, y: bottom } },
      east: { p: { x: g.x1, y: top }, dir: { x: 1, y: 0 }, far: { x: g.width + OFFSCREEN, y: top } },
      south: { p: { x: southOut, y: g.stemBottom }, dir: { x: 0, y: 1 }, far: { x: southOut, y: g.height + OFFSCREEN } },
    },
  } satisfies Record<'entry' | 'exit', Record<Arm, { p: Point; dir: Point; far: Point }>>
}

/**
 * A route sampled as a polyline. Distance `d` is measured along the route with 0 at the box
 * entry: negative on the approach, [0, boxLen] inside the box, beyond that on the exit lane.
 */
export class Route {
  readonly movement: Movement
  readonly approachLen: number
  readonly boxLen: number
  readonly exitLen: number
  private readonly xs: number[] = []
  private readonly ys: number[] = []
  private readonly ds: number[] = []

  constructor(movement: Movement, pts: Point[], approachLen: number, boxLen: number) {
    this.movement = movement
    this.approachLen = approachLen
    this.boxLen = boxLen
    let d = -approachLen
    pts.forEach((p, i) => {
      if (i > 0) d += Math.hypot(p.x - pts[i - 1].x, p.y - pts[i - 1].y)
      this.xs.push(p.x)
      this.ys.push(p.y)
      this.ds.push(d)
    })
    this.exitLen = d - boxLen
  }

  get end(): number {
    return this.ds[this.ds.length - 1]
  }

  /** Lane-centre point and unit heading at distance `d` (extrapolated past either end). */
  at(d: number, out: { x: number; y: number; hx: number; hy: number }): void {
    const ds = this.ds
    let i = 1
    if (d >= ds[ds.length - 1]) i = ds.length - 1
    else if (d > ds[0]) {
      let lo = 1
      let hi = ds.length - 1
      while (lo < hi) {
        const mid = (lo + hi) >> 1
        if (ds[mid] < d) lo = mid + 1
        else hi = mid
      }
      i = lo
    }
    const seg = ds[i] - ds[i - 1] || 1
    const hx = (this.xs[i] - this.xs[i - 1]) / seg
    const hy = (this.ys[i] - this.ys[i - 1]) / seg
    const k = d - ds[i - 1]
    out.x = this.xs[i - 1] + hx * k
    out.y = this.ys[i - 1] + hy * k
    out.hx = hx
    out.hy = hy
  }

  /** Points inside the box, for conflict checks. */
  boxPoints(): Point[] {
    const out: Point[] = []
    for (let i = 0; i < this.ds.length; i++) {
      if (this.ds[i] >= -0.5 && this.ds[i] <= this.boxLen + 0.5) out.push({ x: this.xs[i], y: this.ys[i] })
    }
    return out
  }
}

const CURVE_SAMPLES = 24
/** Bezier handle length for a near-circular quarter turn, as a share of its radius. */
const KAPPA = 0.552

function bezier(p0: Point, p1: Point, p2: Point, p3: Point, t: number): Point {
  const u = 1 - t
  const a = u * u * u
  const b = 3 * u * u * t
  const c = 3 * u * t * t
  const d = t * t * t
  return { x: a * p0.x + b * p1.x + c * p2.x + d * p3.x, y: a * p0.y + b * p1.y + c * p2.y + d * p3.y }
}

export function buildRoutes(g: Geometry): Record<string, Route> {
  const e = ends(g)
  const routes: Record<string, Route> = {}
  for (const m of MOVEMENTS) {
    const a = e.entry[m.from]
    const b = e.exit[m.to]
    const pts: Point[] = [a.far, a.p]
    // Quarter turns: the handles follow the entry and exit headings, so the radius comes from
    // the geometry: left turns hug the near corner (tight), right turns cross the far lane
    // (wide). Straight movements use the same sampling with handles on the line.
    const span = Math.max(Math.abs(b.p.x - a.p.x), Math.abs(b.p.y - a.p.y))
    const h = m.turn === 'straight' ? span / 3 : span * KAPPA
    const c1 = { x: a.p.x + a.dir.x * h, y: a.p.y + a.dir.y * h }
    const c2 = { x: b.p.x - b.dir.x * h, y: b.p.y - b.dir.y * h }
    let boxLen = 0
    let prev = a.p
    for (let i = 1; i <= CURVE_SAMPLES; i++) {
      const p = bezier(a.p, c1, c2, b.p, i / CURVE_SAMPLES)
      boxLen += Math.hypot(p.x - prev.x, p.y - prev.y)
      pts.push(p)
      prev = p
    }
    pts.push(b.far)
    const approachLen = Math.hypot(a.p.x - a.far.x, a.p.y - a.far.y)
    routes[m.id] = new Route(m, pts, approachLen, boxLen)
  }
  return routes
}

/** Paths closer than this (lane centres, px) would let two vehicles touch: they conflict. */
const CONFLICT_PX = 44

/**
 * Pairs of movements whose paths through the box cross or merge. Movements from the same
 * arm never conflict: they share a lane and simply follow each other.
 */
export function conflictTable(routes: Record<string, Route>): Record<string, Set<string>> {
  const out: Record<string, Set<string>> = {}
  for (const m of MOVEMENTS) out[m.id] = new Set()
  for (const a of MOVEMENTS) {
    for (const b of MOVEMENTS) {
      if (a.id >= b.id || a.from === b.from) continue
      const pa = routes[a.id].boxPoints()
      const pb = routes[b.id].boxPoints()
      const near = pa.some((p) => pb.some((q) => Math.hypot(p.x - q.x, p.y - q.y) < CONFLICT_PX))
      if (near) {
        out[a.id].add(b.id)
        out[b.id].add(a.id)
      }
    }
  }
  return out
}
