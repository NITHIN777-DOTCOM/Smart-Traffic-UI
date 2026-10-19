/**
 * The Pi → ESP32 signal protocol, exactly as the PPO repo implements it (smart_traffic_ppo @ dfd7c5e).
 * Every constant cites its source; docs/HARDWARE_API.md has the full contract.
 */
import type { Arm } from '../data/types'

/** Head order on the wire (signal_program.py:13; firmware esp32_4head_traffic.ino:12-14). */
export const HEADS = ['North', 'East', 'South', 'West'] as const
export type Head = (typeof HEADS)[number]
export type Aspect = 'red' | 'yellow' | 'green'
export type Aspects = Record<Head, Aspect>

/** J1 is a T-junction: its arms drive the East/South/West heads; North has no road and stays red. */
export const ARM_HEAD: Record<Arm, Head> = { west: 'West', east: 'East', south: 'South' }

/** Bit within a head's 3-bit group (signal_program.py:33). */
const ASPECT_BIT: Record<Aspect, number> = { red: 0, yellow: 1, green: 2 }

/** All four heads red: 0x249 = 585 (esp32_4head_traffic.ino:15). */
export const MASK_ALL_RED = 0x249

export const SERIAL = {
  /** esp32_client.py:14, intersection.yaml:21, esp32_4head_traffic.ino:8 */
  baud: 115200,
  /** readline timeout for the ack: esp32_client.py:15, intersection.yaml:22 */
  ackTimeoutS: 0.2,
  /** wait for the board's boot banner after (re)opening the port: esp32_client.py:16, 63-65 */
  bootWaitS: 1.5,
}

/** The firmware drives all-red when no frame arrives for this long (esp32_4head_traffic.ino:9-11, 118-119). */
export const WATCHDOG_S = 15
/** One control tick (and one serial frame) per period: intersection.yaml:7, intersection_runner.py:129, 516-519. */
export const CONTROL_PERIOD_S = 5
/** Consecutive failed reads of one camera before the all-red fallback (intersection_runner.py:130-132, default 3). */
export const MAX_FEED_FAILURES = 3
/** Clearance timing (traffic.yaml:6-7; signal_program.py:122-134). */
export const YELLOW_S = 3
export const ALL_RED_S = 2

export const allRed = (): Aspects => ({ North: 'red', East: 'red', South: 'red', West: 'red' })

/** aspects → 12-bit mask; anything malformed encodes as all-red (signal_program.py:30-39). */
export function aspectsToMask(aspects: Aspects): number {
  let mask = 0
  for (let h = 0; h < HEADS.length; h++) {
    const bit = ASPECT_BIT[aspects[HEADS[h]]]
    if (bit === undefined) return MASK_ALL_RED
    mask |= 1 << (h * 3 + bit)
  }
  return mask
}

const headBits = (mask: number, h: number) => (mask >> (h * 3)) & 0x07

/** mask → aspects, reading each head as the firmware does (esp32_4head_traffic.ino:27-34). */
export function maskToAspects(mask: number): Aspects {
  const out = allRed()
  HEADS.forEach((head, h) => {
    const bits = headBits(mask, h)
    out[head] = bits & 0x04 ? 'green' : bits & 0x02 ? 'yellow' : 'red'
  })
  return out
}

/**
 * The firmware's check before applying a mask (esp32_4head_traffic.ino:77-85, 95-101): null if it
 * is applied, otherwise the reason it replies `REJ`.
 */
export function validateMask(mask: number): 'out_of_range' | 'invalid_head' | 'ns_ew_conflict' | null {
  if (!Number.isInteger(mask) || mask < 0 || mask > 0x0fff) return 'out_of_range'
  for (let h = 0; h < 4; h++) {
    const bits = headBits(mask, h)
    if (!bits || bits & (bits - 1)) return 'invalid_head'
  }
  const ns = headBits(mask, 0) & 0x06 || headBits(mask, 2) & 0x06
  const ew = headBits(mask, 1) & 0x06 || headBits(mask, 3) & 0x06
  return ns && ew ? 'ns_ew_conflict' : null
}

/** One frame on the wire: the decimal mask and a newline (esp32_client.py:94). */
export const frame = (mask: number) => `${mask}\n`
/** The firmware's replies (esp32_4head_traffic.ino:97, 101-102, 119). */
export const ackOk = (mask: number) => `OK ${mask}`
export const ackRej = (mask: number, reason: string) => `REJ ${mask} ${reason}`
export const REJ_WATCHDOG = 'REJ 0 watchdog'

/** "N:R E:G S:R W:G": the mask decoded per head in wire order, for the log. */
export function describeMask(mask: number): string {
  const a = maskToAspects(mask)
  return HEADS.map((h) => `${h[0]}:${a[h][0].toUpperCase()}`).join(' ')
}
