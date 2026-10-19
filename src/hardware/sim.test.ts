import { describe, expect, it } from 'vitest'
import type { Mode } from '../data/types'
import { aspectsToMask, allRed, frame, MASK_ALL_RED, maskToAspects, validateMask } from './protocol'
import { HardwareSim, type ProgramSource, type ProgramState } from './sim'

/**
 * A 30 s cycle per mode: green 25 s, yellow 3 s, all-red 2 s.
 * ppo: West+East green, then South; lqf: South first; round_robin: West only.
 */
const source: ProgramSource = (mode: Mode, t: number): ProgramState => {
  const cycle = Math.floor(t / 30)
  const e = t - cycle * 30
  const greens: Record<Mode, ('west' | 'east' | 'south')[][]> = {
    ppo: [['west', 'east'], ['south']],
    lqf: [['south'], ['west', 'east']],
    round_robin: [['west'], ['east']],
  }
  const arms = greens[mode][cycle % 2]
  const phase = e < 25 ? 'green' : e < 28 ? 'yellow' : 'all_red'
  const aspect = phase === 'green' ? 'green' : phase === 'yellow' ? 'yellow' : 'red'
  const out: ProgramState['arms'] = { west: 'red', east: 'red', south: 'red' }
  for (const a of arms) out[a] = aspect
  return { phase, arms: out, clearanceLeftS: phase === 'green' ? 0 : 30 - e }
}

// West + East green, North and South red: N red (bit 0), E green (bit 5), S red (bit 6), W green (bit 11).
const EW_GREEN = 1 | (1 << 5) | (1 << 6) | (1 << 11)

const run = (sim: HardwareSim, from: number, to: number) => {
  for (let t = from; t <= to + 1e-9; t += 0.25) sim.advance(t)
}

describe('protocol (matches the PPO repo)', () => {
  it('encodes aspects in N/E/S/W order with red/yellow/green bits 0/1/2', () => {
    expect(aspectsToMask(allRed())).toBe(MASK_ALL_RED)
    expect(MASK_ALL_RED).toBe(585)
    expect(aspectsToMask({ North: 'red', East: 'green', South: 'red', West: 'green' })).toBe(EW_GREEN)
    expect(maskToAspects(EW_GREEN)).toEqual({ North: 'red', East: 'green', South: 'red', West: 'green' })
    expect(frame(EW_GREEN)).toBe('2145\n')
  })

  it('validates like the firmware', () => {
    expect(validateMask(EW_GREEN)).toBeNull()
    expect(validateMask(4096)).toBe('out_of_range')
    expect(validateMask(0)).toBe('invalid_head')
    expect(validateMask(0b011 | (1 << 3) | (1 << 6) | (1 << 9))).toBe('invalid_head') // two lamps on one head
    // North green and East green together
    expect(validateMask((1 << 2) | (1 << 5) | (1 << 6) | (1 << 9))).toBe('ns_ew_conflict')
  })
})

describe('HardwareSim', () => {
  it('starts all-red, then follows the timeline with OK acks', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    const log = sim.log()
    expect(log.some((e) => e.kind === 'tx' && e.text.startsWith('"585\\n"'))).toBe(true)
    run(sim, 0, 10)
    const snap = sim.snapshot()
    expect(snap.ledMask).toBe(EW_GREEN)
    expect(snap.failsafe.active).toBe(false)
    expect(log.some((e) => e.kind === 'ack' && e.text === 'OK 2145')).toBe(true)
  })

  it('shows yellow and then all-red with the timeline (push on change)', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 26)
    expect(sim.snapshot().leds.West).toBe('yellow')
    run(sim, 26, 29)
    expect(sim.snapshot().leds).toEqual(allRed())
    run(sim, 29, 31)
    expect(sim.snapshot().leds.South).toBe('green')
  })

  it("pushes only once per 5 s tick in the runner's cadence", () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    sim.setCadence('tick')
    run(sim, 0, 26)
    // Yellow began at 25; the 25 s tick carried it.
    expect(sim.snapshot().leds.West).toBe('yellow')
    run(sim, 26, 29.5)
    // No tick between 25 and 30: the LEDs still show the 25 s frame.
    expect(sim.snapshot().leds.West).toBe('yellow')
  })

  it('ESP32 stops acknowledging: Pi fails safe at once, LEDs go all-red on the 15 s watchdog', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 6)
    sim.trigger({ type: 'esp32-stop-ack' })
    run(sim, 6, 10.5)
    let snap = sim.snapshot()
    expect(snap.failsafe).toEqual({ active: true, reason: 'esp32_ack_timeout' })
    expect(snap.program).toEqual(allRed())
    // The ESP32 still holds the last applied frame (sent at the 5 s tick).
    expect(snap.ledMask).toBe(EW_GREEN)
    expect(sim.log().some((e) => e.text.includes('No reply within 0.2 s'))).toBe(true)
    run(sim, 10.5, 15.5)
    expect(sim.log().some((e) => e.text.startsWith('Reopen serial port'))).toBe(true)
    run(sim, 15.5, 20.5)
    snap = sim.snapshot()
    expect(snap.esp32.watchdogTripped).toBe(true)
    expect(snap.ledMask).toBe(MASK_ALL_RED)
  })

  it('camera feed lost: all-red after 3 consecutive failed ticks, recovery after restore', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 1)
    sim.trigger({ type: 'camera-lost', arm: 'south' })
    run(sim, 1, 11) // ticks at 5 and 10: 2 failures
    expect(sim.snapshot().failsafe.active).toBe(false)
    expect(sim.snapshot().cameras.south).toEqual({ ok: false, failures: 2 })
    run(sim, 11, 16) // third failure at 15
    expect(sim.snapshot().failsafe.reason).toBe('safe_all_red_feed_failure:south')
    expect(sim.snapshot().leds).toEqual(allRed())
    sim.trigger({ type: 'restore' })
    run(sim, 16, 21) // tick at 20: feed back, decide, green at once (all-red held > 2 s)
    const snap = sim.snapshot()
    expect(snap.failsafe.active).toBe(false)
    expect(snap.cameras.south.failures).toBe(0)
    expect(snap.leds.West).toBe('green')
  })

  it('policy/validation error: all-red for one tick, then the runner decides again', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 6)
    sim.trigger({ type: 'policy-error' })
    run(sim, 6, 11)
    expect(sim.snapshot().failsafe.reason).toBe('policy_failure: validation error')
    expect(sim.snapshot().leds).toEqual(allRed())
    run(sim, 11, 16)
    expect(sim.snapshot().failsafe.active).toBe(false)
    expect(sim.snapshot().leds.West).toBe('green')
  })

  it('mode switch during green waits for yellow + all-red before the new mode', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 8)
    sim.trigger({ type: 'mode-switch', mode: 'lqf' })
    expect(sim.snapshot().pendingMode).toBe('lqf')
    run(sim, 8, 10)
    expect(sim.snapshot().leds.West).toBe('yellow')
    run(sim, 10, 12)
    expect(sim.snapshot().leds).toEqual(allRed())
    run(sim, 12, 14)
    const snap = sim.snapshot()
    expect(snap.mode).toBe('lqf')
    expect(snap.pendingMode).toBeNull()
    expect(snap.leds.South).toBe('green') // LQF's first green in this cycle
    expect(sim.log().some((e) => e.proposed && e.text.startsWith('POST /api/mode'))).toBe(true)
  })

  it('mode switch during a clearance takes effect when that clearance ends', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 26) // yellow 25-28, all-red 28-30
    sim.trigger({ type: 'mode-switch', mode: 'round_robin' })
    run(sim, 26, 29.9)
    expect(sim.snapshot().mode).toBe('ppo')
    run(sim, 29.9, 31)
    expect(sim.snapshot().mode).toBe('round_robin')
    expect(sim.snapshot().leds.East).toBe('green') // round robin's second step: East
  })

  it('restore after an ack timeout: the next good ack ends the fail-safe', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 6)
    sim.trigger({ type: 'esp32-stop-ack' })
    run(sim, 6, 11)
    sim.trigger({ type: 'restore' })
    run(sim, 11, 16)
    const snap = sim.snapshot()
    expect(snap.failsafe.active).toBe(false)
    expect(snap.esp32.acking).toBe(true)
    expect(snap.ledMask).toBe(EW_GREEN)
  })

  it('resync (seek) keeps faults and continues from the new time', () => {
    const sim = new HardwareSim(source, 'ppo', 0)
    run(sim, 0, 3)
    sim.trigger({ type: 'camera-lost', arm: 'west' })
    sim.resync(100)
    run(sim, 100, 116)
    expect(sim.snapshot().failsafe.reason).toBe('safe_all_red_feed_failure:west')
  })
})
