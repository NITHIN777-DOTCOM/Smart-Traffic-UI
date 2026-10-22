import { describe, expect, it } from 'vitest'
import { junctionStateAt } from '../signals'
import type { Decision } from '../types'
import sample from './__fixtures__/live_messages.json'
import { mergeSegment } from './ApiDataSource'
import { isDecision, isDeviceStatus, isMetrics, isModeChange, isSeriesPoint } from './guards'

/**
 * The live backend's messages against src/data/types.ts. The fixture is written by
 * bridge/tests/test_server.py from a running server (synthetic frames, real pipeline code),
 * so a change on either side that breaks the contract fails here or there.
 */
describe('live backend contract', () => {
  it('sends only well-formed Decisions on /ws/decisions', () => {
    expect(sample.decisions.length).toBeGreaterThan(3)
    for (const d of sample.decisions) expect(isDecision(d), JSON.stringify(d)).toBe(true)
    // Everything else carries a `type` and is never mistaken for a Decision.
    for (const m of [sample.hello, ...sample.others]) {
      expect(m).toHaveProperty('type')
      expect(isDecision(m)).toBe(false)
    }
  })

  it('answers the REST endpoints in the shapes the UI reads', () => {
    expect(isDeviceStatus(sample.status)).toBe(true)
    expect(isMetrics(sample.metrics)).toBe(true)
    expect(sample.metrics.ppo.avgWaitS).toBeNull()
    expect(sample.history.every(isModeChange)).toBe(true)
    expect(sample.modes).toEqual({ ppo: true, lqf: true, round_robin: true })
    for (const points of Object.values(sample.evidence.series)) expect(points.every(isSeriesPoint)).toBe(true)
  })

  it('closes a green with 3 s yellow + 2 s all-red before the next green', () => {
    const segs = (sample.decisions as Decision[]).filter((d) => d.yellowS === 3 && d.durationS > 1)
    expect(segs.length).toBeGreaterThan(0)
    const d = segs[0]
    const end = d.t + d.durationS
    expect(junctionStateAt(d, end - 0.1).phase).toBe('green')
    expect(junctionStateAt(d, end + 1).phase).toBe('yellow')
    expect(junctionStateAt(d, end + 4).phase).toBe('all_red')
  })

  it('keeps the open segment green until the next decision', () => {
    const open = (sample.decisions as Decision[]).filter((d) => d.yellowS === 0 && d.allRedS === 0)
    expect(open.length).toBeGreaterThan(0)
    const d = open[0]
    expect(junctionStateAt(d, d.t + d.durationS + 10).phase).toBe('green')
  })

  it('rejects malformed messages', () => {
    const good = sample.decisions[0]
    expect(isDecision({ ...good, arms: ['north'] })).toBe(false)
    expect(isDecision({ ...good, queue: { west: 1 } })).toBe(false)
    expect(isDecision({ ...good, extra: 1 })).toBe(false)
  })
})

describe('merging a segment that arrives again', () => {
  const base = sample.decisions[0] as Decision
  const open = (durationS: number, extendedAt?: number[]): Decision => ({ ...base, t: 35, durationS, yellowS: 0, allRedS: 0, ...(extendedAt ? { extendedAt } : {}) })
  const closed = (durationS: number): Decision => ({ ...base, t: 35, durationS, yellowS: 3, allRedS: 2 })

  it('never lets a stale open copy reopen a closed segment', () => {
    expect(mergeSegment(closed(55), open(25))).toEqual(closed(55))
  })
  it('takes the closed version when it arrives', () => {
    expect(mergeSegment(open(55, [60]), closed(55))).toEqual(closed(55))
  })
  it('keeps the longer green and every extension between open versions', () => {
    const m = mergeSegment(open(55, [60]), open(25))
    expect(m.durationS).toBe(55)
    expect(m.extendedAt).toEqual([60])
    expect(mergeSegment(open(25), open(55, [60])).durationS).toBe(55)
  })
})
