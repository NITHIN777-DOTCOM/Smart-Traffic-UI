import { UI_CONFIG } from '../../config/ui'
import type { ClipClock } from '../../data/clock'
import { ARMS } from '../../data/signals'
import type { Arm, Signal } from '../../data/types'
import { buildRoutes, conflictTable, MOVEMENTS, OFFSCREEN, type Geometry, type Movement, type Route } from './movements'
import { between, mixSeed, mulberry32, weighted, type Rng } from '../../lib/rng'
import { VEHICLES, type VehicleKind } from './vehicles'

/**
 * Traffic animation for the Live Junction: one simulation across the three arms and the
 * junction box, drawn on one shared layer. Each vehicle follows a route (approach lane →
 * Bezier path through the box → exit lane) from off-screen to off-screen; nothing fades out
 * or respawns. Distances are px along the route, with 0 where it enters the box.
 *
 * The simulation steps in fixed 1/60 s increments of clip time and draws all its randomness
 * from a seeded PRNG that is re-seeded from (seed, clip time) on every seek, so the same seed
 * gives the same animation. Only the look is random: queues and vehicle counts follow the data.
 *
 * Live (the clock follows the backend), the scene is built once and then only ever stepped:
 * vehicles keep their state across decisions, re-sync, reconnects, loop wraps and pauses, and
 * each step reads just the signal in force now. A frame never simulates more than
 * MAX_LIVE_FRAME_S, so nothing can jump.
 */

const STEP_S = 1 / 60
/** Standstill gap between vehicles, px. */
const GAP = 9
const BRAKE_HARD = 420
/** Brake lights come on above this deceleration (px/s²)… */
const BRAKE_LIGHT_DECEL = 30
/** …and stay on until braking has stopped for this long, so they don't flicker. */
const BRAKE_LIGHT_HOLD_S = 0.3
/** Where a stopped vehicle's front bumper rests, before the box edge. */
const STOP_OFFSET = 18
/** On yellow, vehicles this close to the stop line (or unable to stop comfortably) keep going. */
const YELLOW_COMMIT = 28
/** A vehicle claims its path through the box this far (plus its braking distance) before the line. */
const CLAIM_AHEAD = 40
/** A vehicle waiting this long at a green gets priority over conflicting approaches. */
const PRIORITY_WAIT_S = 3
/** Speed through the box: tight left turns are slowest. */
const TURN_SPEED = { left: 48, right: 66, straight: Infinity }
/** Following: another vehicle within this lateral distance of my lane centre line is in my way. */
const FOLLOW_LAT = 24
/** Only vehicles this close are checked for following (px, squared below). */
const FOLLOW_RANGE = 260
/** Replay: a jump in clip time larger than this (seek, a backgrounded tab resuming) rebuilds the scene. */
const MAX_CATCH_UP_S = 3
/** Live: the most clip time one frame may simulate; a longer gap is skipped, never fast-forwarded. */
const MAX_LIVE_FRAME_S = 0.25

export interface ArmInput {
  signal: Signal
  /** How many vehicles should be queued on this arm while it is red (from the data). */
  targetQueue: number
  /** How many vehicles should be in view on this arm while it is green (from the data). */
  targetCount: number
}

export type TrafficInputs = Record<Arm, ArmInput>

export interface VehicleView {
  id: number
  kind: VehicleKind
  color: string
}

interface Vehicle extends VehicleView {
  route: Route
  d: number
  /** Live: `d` before the last step, and where it is drawn (between the two, see updatePoses). */
  prevD: number
  drawD: number
  v: number
  cruise: number
  accel: number
  brake: number
  len: number
  lateral: number
  /** Allowed through the stop line: its path through the box is claimed. */
  committed: boolean
  /** Seconds spent waiting at the stop line on green (as the front vehicle). */
  waitS: number
  braking: boolean
  brakeOffFor: number
  /** Rendered pose: centre, heading in degrees. */
  x: number
  y: number
  angle: number
  /** Lane-centre front point and heading, refreshed each step for following. */
  fx: number
  fy: number
  hx: number
  hy: number
}

const tmp = { x: 0, y: 0, hx: 0, hy: 0 }
const MAX_LEN = Math.max(...Object.values(VEHICLES).map((s) => s.len))

function readSeedOverride(): number | null {
  if (typeof window === 'undefined') return null
  const raw = new URLSearchParams(window.location.search).get('seed')
  return raw !== null && /^\d+$/.test(raw) ? Number(raw) : null
}

export class TrafficEngine {
  private geometry: Geometry | null = null
  private routes: Record<string, Route> = {}
  private conflicts: Record<string, Set<string>> = {}
  private vehicles: Vehicle[] = []
  private roster: VehicleView[] = []
  private rosterDirty = false
  private spawnIn: Record<Arm, number> = { west: 0, east: 0, south: 0 }
  private rng: Rng = mulberry32(0)
  private nextId = 1
  private seedValue = readSeedOverride() ?? UI_CONFIG.traffic.seed
  private simT = 0
  private needsReset = true
  private lastSeekId = -1
  private raf = 0
  private readonly rosterListeners = new Set<() => void>()
  private readonly frameListeners = new Set<() => void>()
  private readonly clock: ClipClock
  private readonly getInputs: (t: number) => TrafficInputs
  /** Debug: frames drawn in the last second. */
  fps = 0
  /** Debug: performance.now() when the last frame was drawn (the stress check times frames by it). */
  lastFrameAt = 0
  private fpsFrames = 0
  private fpsSince = 0

  constructor(clock: ClipClock, getInputs: (t: number) => TrafficInputs) {
    this.clock = clock
    this.getInputs = getInputs
  }

  get seed(): number {
    return this.seedValue
  }

  get count(): number {
    return this.vehicles.length
  }

  /** Debug: a new seed, and the scene rebuilt from it. */
  reshuffle(seed = (this.seedValue * 1103515245 + 12345) % 2147483648): void {
    this.seedValue = seed
    this.needsReset = true
  }

  start(): void {
    this.fpsSince = performance.now()
    const loop = (now: number) => {
      this.frame()
      this.fpsFrames++
      if (now - this.fpsSince >= 1000) {
        this.fps = Math.round((this.fpsFrames * 1000) / (now - this.fpsSince))
        this.fpsFrames = 0
        this.fpsSince = now
      }
      this.raf = requestAnimationFrame(loop)
    }
    this.raf = requestAnimationFrame(loop)
  }

  stop(): void {
    cancelAnimationFrame(this.raf)
  }

  /** New layout (first measurement or a resize). Vehicles keep their place relative to the box. */
  setGeometry(g: Geometry): void {
    const old = this.geometry
    if (old && Object.keys(g).every((k) => Math.abs(g[k as keyof Geometry] - old[k as keyof Geometry]) < 0.5)) return
    this.geometry = g
    this.routes = buildRoutes(g)
    this.conflicts = conflictTable(this.routes)
    for (const v of this.vehicles) v.route = this.routes[v.route.movement.id]
    if (!old) this.needsReset = true
    else this.updatePoses()
  }

  subscribeRoster = (cb: () => void): (() => void) => {
    this.rosterListeners.add(cb)
    return () => this.rosterListeners.delete(cb)
  }

  getRoster = (): VehicleView[] => this.roster

  /** Called after every frame's step; read the poses with `forEachPose`. */
  subscribeFrame = (cb: () => void): (() => void) => {
    this.frameListeners.add(cb)
    return () => this.frameListeners.delete(cb)
  }

  forEachPose(cb: (id: number, x: number, y: number, angle: number, braking: boolean) => void): void {
    for (const v of this.vehicles) cb(v.id, v.x, v.y, v.angle, v.braking)
  }

  private frame(): void {
    if (!this.geometry) return
    this.lastFrameAt = performance.now()
    const snap = this.clock.getSnapshot()
    const t = this.clock.now()
    const dur = this.clock.duration
    const seeked = snap.seekId !== this.lastSeekId
    this.lastSeekId = snap.seekId

    // Clip time since the last step. The clip looping back to 0:00 is not a jump: traffic carries on.
    let delta = (t - this.simT + dur) % dur
    if (delta > dur - 1) delta = 0 // float noise just behind the clock
    if (snap.live && !this.needsReset) {
      // Live: the road is never rebuilt. A re-sync, a gap or a long frame only moves the
      // simulation's clock: vehicles stay where they are and carry on under the signal now.
      if (seeked || delta > MAX_LIVE_FRAME_S) {
        this.simT = t
        delta = 0
        for (const v of this.vehicles) v.prevD = v.d
      }
    } else if (this.needsReset || seeked || delta > MAX_CATCH_UP_S) {
      this.reset(t)
      delta = 0
    }
    const steps = Math.floor(delta / STEP_S)
    for (let i = 0; i < steps; i++) {
      this.simT = (this.simT + STEP_S) % dur
      this.step(this.getInputs(this.simT))
    }
    // Live: draw each vehicle part-way between its last two steps, by how far the clock is into
    // the next one, so the motion per frame follows the clock exactly instead of whole 1/60 s
    // steps (0, 1 or 2 of them a frame, depending on frame timing). Replay draws the step itself.
    const alpha = snap.live ? Math.min(1, (delta - steps * STEP_S) / STEP_S) : 1
    this.updatePoses(alpha)
    if (this.rosterDirty) {
      this.rosterDirty = false
      this.roster = this.vehicles.map(({ id, kind, color }) => ({ id, kind, color }))
      this.rosterListeners.forEach((l) => l())
    }
    this.frameListeners.forEach((l) => l())
  }

  // ---------- Scene ----------

  private reset(t: number): void {
    this.needsReset = false
    this.simT = t
    this.rng = mulberry32(mixSeed(this.seedValue, Math.round(t * 10)))
    this.vehicles = []
    this.rosterDirty = true
    const inputs = this.getInputs(t)
    for (const arm of ARMS) {
      const input = inputs[arm]
      this.spawnIn[arm] = between(this.rng, 0.2, 1)
      const visible = this.visibleFrom(arm)
      if (input.signal === 'green') {
        // Moving traffic, spaced out, plus a few vehicles already through the box.
        let front = -STOP_OFFSET - between(this.rng, 20, 80)
        for (let n = 0; n < input.targetCount; n++) {
          const v = this.newVehicle(arm, front)
          if (front - v.len < visible) break
          v.v = v.cruise * 0.85
          this.vehicles.push(v)
          front -= v.len + between(this.rng, 70, 150)
        }
        for (let n = Math.floor(between(this.rng, 1, 3)); n > 0; n--) {
          const v = this.newVehicle(arm, 0)
          v.d = v.route.boxLen + v.len + between(this.rng, 30, v.route.exitLen - OFFSCREEN)
          v.v = v.cruise
          v.committed = true
          const along = (o: Vehicle) => o.d - o.route.boxLen
          const clash = this.vehicles.some(
            (o) => o.route.movement.to === v.route.movement.to && Math.abs(along(o) - along(v)) < o.len + v.len + GAP,
          )
          if (!clash) {
            this.vehicles.push(v)
          }
        }
      } else {
        // A standing queue at the stop line.
        let front = -STOP_OFFSET
        for (let n = 0; n < Math.round(input.targetQueue); n++) {
          const v = this.newVehicle(arm, front)
          if (front - v.len < visible) break
          v.braking = true
          this.vehicles.push(v)
          front -= v.len + GAP
        }
      }
    }
    for (const v of this.vehicles) v.prevD = v.d
    this.updatePoses()
  }

  /** Route distance where an arm's approach comes into view. */
  private visibleFrom(arm: Arm): number {
    const route = this.routes[MOVEMENTS.find((m) => m.from === arm)!.id]
    return -(route.approachLen - OFFSCREEN)
  }

  private newVehicle(arm: Arm, d: number): Vehicle {
    const rng = this.rng
    const { mix, turnShare, speedJitter } = UI_CONFIG.traffic
    const kind = weighted(rng, mix)
    const spec = VEHICLES[kind]
    const options = MOVEMENTS.filter((m) => m.from === arm)
    const straight = options.find((m) => m.turn === 'straight')
    const turns = options.filter((m) => m.turn !== 'straight')
    let movement: Movement
    if (straight && rng() >= turnShare[arm]) movement = straight
    else movement = turns[Math.floor(rng() * turns.length)]
    const color = spec.colors[Math.floor(rng() * spec.colors.length)]
    const cruise = spec.cruise * between(rng, 1 - speedJitter, 1 + speedJitter)
    // Slight offset within the 100 px lane; narrow two-wheelers wander more.
    const lateral = between(rng, -1, 1) * Math.min(14, (100 - spec.width) / 2 - 22)
    return {
      id: this.nextId++,
      kind,
      color,
      route: this.routes[movement.id],
      d,
      prevD: d,
      drawD: d,
      v: 0,
      cruise,
      accel: spec.accel,
      brake: spec.brake,
      len: spec.len,
      lateral,
      committed: false,
      waitS: 0,
      braking: false,
      brakeOffFor: 0,
      x: 0,
      y: 0,
      angle: 0,
      fx: 0,
      fy: 0,
      hx: 1,
      hy: 0,
    }
  }

  // ---------- Simulation ----------

  private step(inputs: TrafficInputs): void {
    const dt = STEP_S
    const vs = this.vehicles
    for (const v of vs) {
      v.prevD = v.d
      v.route.at(v.d, tmp)
      v.fx = tmp.x
      v.fy = tmp.y
      v.hx = tmp.hx
      v.hy = tmp.hy
    }

    // Claims on the box: committed vehicles whose rear has not yet left it.
    const claimed = vs.filter((v) => v.committed && v.d - v.len < v.route.boxLen)
    const blocked = (m: Movement) => {
      const conflicts = this.conflicts[m.id]
      return claimed.some((c) => conflicts.has(c.route.movement.id))
    }

    // The front-most uncommitted vehicle on each approach decides whether to go.
    const heads: Vehicle[] = []
    for (const arm of ARMS) {
      let head: Vehicle | undefined
      for (const v of vs) {
        if (v.committed || v.route.movement.from !== arm) continue
        if (!head || v.d > head.d) head = v
      }
      if (!head) continue
      const toLine = -STOP_OFFSET - head.d
      if (toLine < -0.5) {
        // Past the line already (e.g. the light changed under it): it has to clear the box.
        head.committed = true
        claimed.push(head)
        continue
      }
      const green = inputs[arm].signal === 'green'
      head.waitS = green && toLine < 5 && head.v < 3 ? head.waitS + dt : 0
      heads.push(head)
    }
    for (const head of heads) {
      const toLine = -STOP_OFFSET - head.d
      const stopDist = (head.v * head.v) / (2 * head.brake)
      if (toLine > stopDist + CLAIM_AHEAD) continue
      const { signal } = inputs[head.route.movement.from]
      const mayGo =
        signal === 'green' ||
        (signal === 'yellow' && head.v > 20 && (toLine < YELLOW_COMMIT || stopDist > toLine - 2))
      // A vehicle kept waiting at a green (e.g. turning across steady oncoming traffic) gets its
      // turn: conflicting approaches hold back until it has gone. The longest wait goes first.
      const conflicts = this.conflicts[head.route.movement.id]
      const yields = heads.some(
        (h) => h !== head && h.waitS > PRIORITY_WAIT_S && h.waitS > head.waitS && conflicts.has(h.route.movement.id),
      )
      if (mayGo && !yields && !blocked(head.route.movement)) {
        head.committed = true
        claimed.push(head)
      }
    }

    for (const v of vs) {
      // Nearest obstacle ahead: any vehicle part within FOLLOW_LAT of my path's heading line.
      let gap = Infinity
      let gapV = 0
      for (const o of vs) {
        if (o === v) continue
        const dx = o.fx - v.fx
        const dy = o.fy - v.fy
        if (dx * dx + dy * dy > FOLLOW_RANGE * FOLLOW_RANGE + o.len * o.len) continue
        // Sample the other vehicle's footprint from front to rear.
        const n = Math.max(1, Math.ceil(o.len / 20))
        for (let k = 0; k <= n; k++) {
          o.route.at(o.d - (o.len * k) / n, tmp)
          const rx = tmp.x - v.fx
          const ry = tmp.y - v.fy
          const lon = rx * v.hx + ry * v.hy
          if (lon <= 0.5 || lon >= gap) continue
          if (Math.abs(rx * v.hy - ry * v.hx) > FOLLOW_LAT) continue
          gap = lon
          gapV = Math.max(0, o.v * (o.hx * v.hx + o.hy * v.hy))
        }
      }
      let limit = gap - GAP
      let limitV = gapV
      if (!v.committed && v.d <= -STOP_OFFSET + 0.5 && -STOP_OFFSET - v.d < limit) {
        limit = -STOP_OFFSET - v.d
        limitV = 0
      }

      // Fastest speed that can still slow to the limit's speed in the space left, and to the
      // turn speed by the time the vehicle reaches the box.
      let vTarget = v.cruise
      if (limit < Infinity) vTarget = Math.min(vTarget, Math.sqrt(limitV ** 2 + 2 * v.brake * Math.max(0, limit - 0.5)))
      const turnV = TURN_SPEED[v.route.movement.turn]
      if (turnV < Infinity) {
        if (v.d < 0) vTarget = Math.min(vTarget, Math.sqrt(turnV ** 2 + 2 * v.brake * -v.d))
        else if (v.d < v.route.boxLen) vTarget = Math.min(vTarget, turnV)
      }
      const prev = v.v
      v.v = Math.max(0, v.v + Math.min(Math.max(vTarget - v.v, -BRAKE_HARD * dt), v.accel * dt))
      v.d += Math.min(v.v * dt, Math.max(0, limit))

      const braking = v.d < 0 && ((prev - v.v) / dt > BRAKE_LIGHT_DECEL || v.v < 3)
      v.brakeOffFor = braking ? 0 : v.brakeOffFor + dt
      v.braking = braking || (v.braking && v.brakeOffFor < BRAKE_LIGHT_HOLD_S)
    }

    const before = vs.length
    this.vehicles = vs.filter((v) => v.d < v.route.end)
    if (this.vehicles.length !== before) this.rosterDirty = true
    for (const arm of ARMS) this.spawn(arm, inputs[arm])
  }

  /** New vehicles enter off-screen at the far end of each approach, as many as the data asks for. */
  private spawn(arm: Arm, input: ArmInput): void {
    this.spawnIn[arm] -= STEP_S
    if (this.spawnIn[arm] > 0) return
    let last: Vehicle | undefined
    let waiting = 0
    for (const v of this.vehicles) {
      if (v.route.movement.from !== arm || v.committed) continue
      waiting++
      if (!last || v.d < last.d) last = v
    }
    const target = input.signal === 'green' ? input.targetCount : input.targetQueue
    if (waiting >= Math.round(target)) return
    // Room for the longest vehicle behind the last one (checked before drawing any randomness).
    const entry = -this.routes[MOVEMENTS.find((m) => m.from === arm)!.id].approachLen
    if (last && last.d - last.len - GAP < entry + MAX_LEN + 20) return
    const v = this.newVehicle(arm, 0)
    v.d = v.prevD = v.drawD = entry + v.len
    v.v = v.cruise * 0.9
    this.vehicles.push(v)
    this.rosterDirty = true
    this.spawnIn[arm] = input.signal === 'green' ? between(this.rng, 1, 2.4) : between(this.rng, 0.6, 1.4)
  }

  /** `alpha` 1 draws each vehicle at its step; below 1, part-way from the step before (live). */
  private updatePoses(alpha = 1): void {
    const px = (n: number) => Math.round(n * 2) / 2
    for (const v of this.vehicles) {
      v.drawD = alpha >= 1 ? v.d : v.prevD + (v.d - v.prevD) * alpha
      v.route.at(v.drawD - v.len / 2, tmp)
      v.x = px(tmp.x - tmp.hy * v.lateral)
      v.y = px(tmp.y + tmp.hx * v.lateral)
      v.angle = Math.round((Math.atan2(tmp.hy, tmp.hx) * 180) / Math.PI * 2) / 2
    }
  }
}
