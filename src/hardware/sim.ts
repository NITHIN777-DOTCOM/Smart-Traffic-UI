/**
 * Simulated Raspberry Pi + ESP32 signal hardware for one node, driven by clip time.
 *
 * It replays what the PPO repo's edge runner (intersection_runner.py) and the four-head ESP32
 * firmware would do while following a recorded timeline, and lets the Hardware page inject the
 * failures the runner handles. Behaviour mirrors the repo:
 * - one control tick every 5 s; each tick reads every camera, decides, and pushes one serial frame
 *   (intersection_runner.py:335-440, 516-519);
 * - a frame is the decimal 12-bit mask + "\n"; the ESP32 answers `OK <mask>` or `REJ ...`
 *   (esp32_client.py:94-104, esp32_4head_traffic.ino:95-103);
 * - no matching ack within 0.2 s → the port is closed and the signal program drops to all-red
 *   (esp32_client.py:99-108, intersection_runner.py:328-332); the next tick reopens the port;
 * - a camera that fails 3 ticks in a row → all-red until its feed is back (intersection_runner.py:372-378, 398-408);
 * - a policy/validation exception → all-red for that tick (intersection_runner.py:435-439);
 * - the ESP32 drives all-red itself if no frame arrives for 15 s (esp32_4head_traffic.ino:118-119).
 * Things the repo does not define (switching the controller at run time, pushing on every aspect
 * change) are marked "proposed" in the log.
 *
 * A real Pi client can replace this behind the same `HardwareModel` interface.
 */
import type { Arm, Mode } from '../data/types'
import {
  ALL_RED_S,
  ARM_HEAD,
  aspectsToMask,
  ackOk,
  ackRej,
  allRed,
  CONTROL_PERIOD_S,
  describeMask,
  frame,
  MASK_ALL_RED,
  maskToAspects,
  MAX_FEED_FAILURES,
  REJ_WATCHDOG,
  SERIAL,
  validateMask,
  WATCHDOG_S,
  YELLOW_S,
  type Aspects,
} from './protocol'

/** What the recorded timeline says at clip time t (the signal program's normal output). */
export interface ProgramState {
  phase: 'green' | 'yellow' | 'all_red'
  arms: Record<Arm, 'green' | 'yellow' | 'red'>
  /** Seconds until the current yellow/all-red clearance ends (0 when green). */
  clearanceLeftS: number
}

export type ProgramSource = (mode: Mode, t: number) => ProgramState

export type LogKind = 'tx' | 'ack' | 'error' | 'pi' | 'esp' | 'ui' | 'camera'

export interface LogEntry {
  id: number
  t: number
  kind: LogKind
  /** Who speaks: "Pi → ESP32", "ESP32 → Pi", "Pi", "ESP32", "UI → Pi", "Camera". */
  from: string
  text: string
  /** Not defined in the PPO repo: the UI's proposed behaviour. */
  proposed?: boolean
}

/**
 * Push cadence. `tick`: one frame per 5 s control tick, as intersection_runner.py does.
 * `change` (proposed): also push as soon as the aspects change, so the LEDs show the
 * 3 s yellow and 2 s all-red exactly; the 5 s tick frame stays as the keep-alive.
 */
export type PushCadence = 'tick' | 'change'

export type HardwareEvent =
  | { type: 'esp32-stop-ack' }
  | { type: 'camera-lost'; arm: Arm }
  | { type: 'policy-error' }
  | { type: 'mode-switch'; mode: Mode }
  | { type: 'restore' }

export interface HardwareSnapshot {
  t: number
  mode: Mode
  /** A mode switch waiting for the clearance to finish. */
  pendingMode: Mode | null
  /** What the Pi's signal program outputs now. */
  program: Aspects
  /** What the ESP32 has applied (its LEDs). */
  leds: Aspects
  ledMask: number
  failsafe: { active: boolean; reason: string | null }
  esp32: { acking: boolean; lastAckT: number | null; watchdogTripped: boolean }
  cameras: Record<Arm, { ok: boolean; failures: number }>
  /** Clip time of the last frame sent / ack received, for animating the links. */
  lastTxT: number | null
  lastRxT: number | null
  cadence: PushCadence
}

/** The interface the Hardware page talks to; a real Pi client can implement the same. */
export interface HardwareModel {
  advance(t: number): void
  resync(t: number): void
  trigger(e: HardwareEvent): void
  setCadence(c: PushCadence): void
  snapshot(): HardwareSnapshot
  log(): readonly LogEntry[]
  subscribe(cb: () => void): () => void
}

const ARMS: readonly Arm[] = ['west', 'east', 'south']
const LOG_MAX = 400
/** Simulation resolution in clip seconds (yellow/all-red edges land within this). */
const STEP_S = 0.05
const ACK_TIMEOUT = 'esp32_ack_timeout'
const MODE_NAME: Record<Mode, string> = { ppo: 'PPO', lqf: 'LQF', round_robin: 'round robin' }

const fmt = (t: number) => {
  const s = Math.max(0, t)
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${(s % 60).toFixed(1).padStart(4, '0')}`
}
export const formatClipTime = fmt

export class HardwareSim implements HardwareModel {
  private readonly source: ProgramSource
  private t: number
  private mode: Mode
  private cadence: PushCadence = 'change'
  private entries: LogEntry[] = []
  private nextId = 1
  private listeners = new Set<() => void>()

  // Injected faults
  private espNoAck = false
  private lostFeeds = new Set<Arm>()
  private policyErrorNextTick = false

  // Runner state
  private feedFailures: Record<Arm, number> = { west: 0, east: 0, south: 0 }
  private failsafeReason: string | null = null
  private failsafeSince = 0
  /** After a fail-safe clears, the program holds all-red until this time (the 2 s all-red interval). */
  private holdAllRedUntil = -Infinity
  /** Mode switch: the clearance the switch inserted, and the mode it leads to. */
  private switchClearance: { greenHeads: Aspects; yellowUntil: number; allRedUntil: number } | null = null
  private pendingMode: { mode: Mode; at: number } | null = null
  private portOpen = true
  /** After a failed frame, wait for the next tick before sending again (one frame per tick). */
  private holdUntilTick = false
  private lastSentMask: number | null = null

  // ESP32 state
  private ledMask = MASK_ALL_RED
  private lastFrameAtEsp: number
  private watchdogTripped = false
  private lastAckT: number | null = null
  private lastTxT: number | null = null
  private lastRxT: number | null = null

  constructor(source: ProgramSource, mode: Mode, t = 0) {
    this.source = source
    this.mode = mode
    this.t = t
    this.lastFrameAtEsp = t
    this.add('pi', 'Pi', `Edge runner started in ${MODE_NAME[mode]} mode; hardware starts all-red and the first frame verifies it`)
    // The runner pushes the all-red start state before its first tick (intersection_runner.py:281-282).
    this.send(t, MASK_ALL_RED)
    this.send(t, this.mask(t))
  }

  // ---------- public interface ----------

  subscribe(cb: () => void): () => void {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  log(): readonly LogEntry[] {
    return this.entries
  }

  setCadence(c: PushCadence): void {
    if (c === this.cadence) return
    this.cadence = c
    this.add(
      'ui',
      'UI',
      c === 'tick'
        ? 'Push cadence: one frame per 5 s control tick (as intersection_runner.py)'
        : 'Push cadence: on every aspect change + 5 s keep-alive',
      c === 'change',
    )
    this.emit()
  }

  /** Jump to clip time t (seek or loop) without replaying the time in between; faults stay. */
  resync(t: number): void {
    // While frames are not reaching the ESP32, keep how long it has gone without one.
    this.lastFrameAtEsp = this.espNoAck ? t - Math.min(WATCHDOG_S + 1, this.t - this.lastFrameAtEsp) : t
    this.t = t
    this.switchClearance = null
    if (this.pendingMode) this.applyPendingMode()
    this.add('ui', 'UI', `Seek to ${fmt(t)}: the simulation continues from here`)
    this.pushIfChanged(t)
    this.emit()
  }

  advance(t: number): void {
    if (t <= this.t) return
    let s = this.t
    while (s < t - 1e-9) {
      const next = Math.min(t, s + STEP_S)
      if (Math.floor(next / CONTROL_PERIOD_S + 1e-9) > Math.floor(s / CONTROL_PERIOD_S + 1e-9)) {
        this.t = Math.floor(next / CONTROL_PERIOD_S + 1e-9) * CONTROL_PERIOD_S
        this.tick(this.t)
      }
      this.t = next
      this.updateSwitch(next)
      this.pushIfChanged(next)
      this.watchdog(next)
      s = next
    }
    this.t = t
    this.emit()
  }

  trigger(e: HardwareEvent): void {
    const t = this.t
    switch (e.type) {
      case 'esp32-stop-ack':
        if (this.espNoAck) return
        this.espNoAck = true
        this.add('ui', 'UI', 'Simulate: the ESP32 stops acknowledging (serial link lost); frames no longer reach it')
        break
      case 'camera-lost':
        if (this.lostFeeds.has(e.arm)) return
        this.lostFeeds.add(e.arm)
        this.add('ui', 'UI', `Simulate: ${e.arm} camera feed lost`)
        break
      case 'policy-error':
        this.policyErrorNextTick = true
        this.add('ui', 'UI', 'Simulate: the policy/validation step raises at the next tick')
        break
      case 'mode-switch':
        this.switchMode(t, e.mode)
        break
      case 'restore':
        this.espNoAck = false
        this.lostFeeds.clear()
        this.policyErrorNextTick = false
        this.add('ui', 'UI', 'Restore: link, cameras and policy healthy again; recovery happens at the next tick')
        break
    }
    this.emit()
  }

  snapshot(): HardwareSnapshot {
    const cameras = {} as HardwareSnapshot['cameras']
    for (const a of ARMS) cameras[a] = { ok: !this.lostFeeds.has(a), failures: this.feedFailures[a] }
    return {
      t: this.t,
      mode: this.mode,
      pendingMode: this.pendingMode?.mode ?? null,
      program: this.aspects(this.t),
      leds: maskToAspects(this.ledMask),
      ledMask: this.ledMask,
      failsafe: { active: this.failsafeReason !== null, reason: this.failsafeReason },
      esp32: { acking: !this.espNoAck, lastAckT: this.lastAckT, watchdogTripped: this.watchdogTripped },
      cameras,
      lastTxT: this.lastTxT,
      lastRxT: this.lastRxT,
      cadence: this.cadence,
    }
  }

  // ---------- signal program ----------

  /** The Pi's signal-program output at time s. */
  private aspects(s: number, decided = false): Aspects {
    const failsafe = this.failsafeReason !== null && !(decided && this.failsafeReason === ACK_TIMEOUT)
    if (failsafe || s < this.holdAllRedUntil) return allRed()
    const sw = this.switchClearance
    if (sw && s < sw.yellowUntil) return sw.greenHeads
    if (sw && s < sw.allRedUntil) return allRed()
    const st = this.source(this.mode, s)
    const out = allRed()
    for (const a of ARMS) out[ARM_HEAD[a]] = st.arms[a]
    return out
  }

  private mask(s: number, decided = false): number {
    return aspectsToMask(this.aspects(s, decided))
  }

  /** Mode switch (proposed: the repo's runner fixes its controller at start-up). */
  private switchMode(t: number, mode: Mode): void {
    if (mode === this.mode && !this.pendingMode) return
    this.add('ui', 'UI → Pi', `POST /api/mode {"mode":"${mode}"}`, true)
    if (this.failsafeReason !== null) {
      this.mode = mode
      this.pendingMode = null
      this.add('pi', 'Pi', `Mode set to ${MODE_NAME[mode]}; it takes over when the fail-safe clears`, true)
      return
    }
    const st = this.switchClearance ? null : this.source(this.mode, t)
    if (st && st.phase === 'green' && t >= this.holdAllRedUntil) {
      // Green now: run a full clearance (yellow, then all-red) before the new controller's first green.
      const greenHeads = allRed()
      for (const a of ARMS) if (st.arms[a] === 'green') greenHeads[ARM_HEAD[a]] = 'yellow'
      this.switchClearance = { greenHeads, yellowUntil: t + YELLOW_S, allRedUntil: t + YELLOW_S + ALL_RED_S }
      this.pendingMode = { mode, at: t + YELLOW_S + ALL_RED_S }
      this.add('pi', 'Pi', `Switching to ${MODE_NAME[mode]}: yellow ${YELLOW_S} s + all-red ${ALL_RED_S} s first`, true)
    } else {
      // Already clearing: the switch waits for that clearance to finish.
      const end = this.switchClearance ? this.switchClearance.allRedUntil : t + (st?.clearanceLeftS ?? 0)
      this.pendingMode = { mode, at: end }
      this.add('pi', 'Pi', `Switching to ${MODE_NAME[mode]} after the current clearance (at ${fmt(end)})`, true)
    }
  }

  private updateSwitch(s: number): void {
    if (this.pendingMode && s >= this.pendingMode.at - 1e-9) this.applyPendingMode()
    if (this.switchClearance && s >= this.switchClearance.allRedUntil) this.switchClearance = null
  }

  private applyPendingMode(): void {
    const mode = this.pendingMode!.mode
    this.pendingMode = null
    this.mode = mode
    this.add('pi', 'Pi → UI', `{"mode":"${mode}"}: clearance done, ${MODE_NAME[mode]} now drives the signals`, true)
  }

  // ---------- the runner's control tick ----------

  private tick(s: number): void {
    // 1. Read every camera; a failed read reuses the last detections (intersection_runner.py:372-378).
    for (const a of ARMS) {
      if (this.lostFeeds.has(a)) {
        this.feedFailures[a]++
        this.add(
          'camera',
          'Camera',
          `${a}: read failed (${this.feedFailures[a]}/${MAX_FEED_FAILURES} consecutive), reusing last detections`,
        )
      } else if (this.feedFailures[a] > 0) {
        this.feedFailures[a] = 0
        this.add('camera', 'Camera', `${a}: frames again, failure count reset`)
      }
    }
    // 2. Decide, unless a sustained feed failure or a policy error forces all-red.
    const degraded = ARMS.filter((a) => this.feedFailures[a] >= MAX_FEED_FAILURES)
    let reason: string | null = null
    if (degraded.length) reason = `safe_all_red_feed_failure:${degraded.join(',')}`
    else if (this.policyErrorNextTick) {
      this.policyErrorNextTick = false
      reason = 'policy_failure: validation error'
    }
    if (reason) this.enterFailsafe(s, reason)
    else if (this.failsafeReason !== null && this.failsafeReason !== ACK_TIMEOUT) this.leaveFailsafe(s)
    // 3. Push this tick's frame (also the keep-alive for the ESP32's watchdog).
    this.holdUntilTick = false
    if (!this.portOpen) {
      this.add('pi', 'Pi', `Reopen serial port at ${SERIAL.baud} baud, wait ${SERIAL.bootWaitS} s for the boot banner`)
      this.portOpen = true
    }
    // The runner decides before it pushes, so after an ack timeout the frame carries the decided
    // aspects; only a good ack lets them through (intersection_runner.py:413-440, 328-332).
    this.send(s, this.mask(s, true))
  }

  private enterFailsafe(s: number, reason: string): void {
    if (this.failsafeReason === reason) {
      this.add('pi', 'Pi', `Still all-red (${reason})`)
      return
    }
    this.failsafeReason = reason
    this.failsafeSince = s
    this.switchClearance = null
    this.add('error', 'Pi', `SignalProgram.fail_safe(): all-red (${reason})`)
  }

  private leaveFailsafe(s: number): void {
    const was = this.failsafeReason
    this.failsafeReason = null
    // The program has been all-red since the fail-safe; the next green may start once the 2 s
    // all-red interval has elapsed (signal_program.py:131-133, 154-156).
    this.holdAllRedUntil = Math.max(s, this.failsafeSince + ALL_RED_S)
    this.add('pi', 'Pi', `Recovered from ${was}: new decision, green after the all-red interval`)
  }

  // ---------- serial link ----------

  private pushIfChanged(s: number): void {
    if (this.cadence !== 'change' || this.holdUntilTick) return
    const m = this.mask(s)
    if (m !== this.lastSentMask) this.send(s, m, true)
  }

  private send(s: number, mask: number, proposed = false): void {
    this.lastSentMask = mask
    this.lastTxT = s
    this.add('tx', 'Pi → ESP32', `${JSON.stringify(frame(mask))}  (${describeMask(mask)})`, proposed)
    if (this.espNoAck) {
      this.add('error', 'Pi', `No reply within ${SERIAL.ackTimeoutS} s: "ESP32 invalid acknowledgement for mask ${mask}: ''"; port closed`)
      this.portOpen = false
      this.holdUntilTick = true
      if (this.failsafeReason !== ACK_TIMEOUT) {
        this.failsafeReason = ACK_TIMEOUT
        this.failsafeSince = s
        this.switchClearance = null
        this.add('error', 'Pi', 'SignalProgram.fail_safe(): all-red (no ESP32 acknowledgement)')
      }
      return
    }
    const err = validateMask(mask)
    this.lastFrameAtEsp = s
    this.lastRxT = s
    if (err) {
      this.ledMask = MASK_ALL_RED
      this.add('ack', 'ESP32 → Pi', ackRej(mask, err))
      this.enterFailsafe(s, `esp32_rejected:${err}`)
      return
    }
    this.ledMask = mask
    this.watchdogTripped = false
    this.lastAckT = s
    this.add('ack', 'ESP32 → Pi', ackOk(mask))
    // An ack-timeout fail-safe lasts until the next good exchange (the runner re-decides each tick).
    if (this.failsafeReason === ACK_TIMEOUT) this.leaveFailsafe(s)
  }

  private watchdog(s: number): void {
    if (this.watchdogTripped || this.ledMask === MASK_ALL_RED) return
    if (s - this.lastFrameAtEsp > WATCHDOG_S) {
      this.watchdogTripped = true
      this.ledMask = MASK_ALL_RED
      this.add('esp', 'ESP32', `No frame for ${WATCHDOG_S} s: watchdog drives all-red, prints "${REJ_WATCHDOG}" (the Pi cannot hear it)`)
    }
  }

  /** Log at the simulation's current clip time. */
  private add(kind: LogKind, from: string, text: string, proposed = false): void {
    this.entries.push({ id: this.nextId++, t: this.t, kind, from, text, proposed: proposed || undefined })
    if (this.entries.length > LOG_MAX) this.entries.splice(0, this.entries.length - LOG_MAX)
  }

  private emit(): void {
    this.listeners.forEach((l) => l())
  }
}

