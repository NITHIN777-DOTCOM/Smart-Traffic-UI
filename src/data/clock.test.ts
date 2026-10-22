import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ClipClock } from './clock'

let fakeNow = 0
beforeEach(() => {
  fakeNow = 1000
  vi.spyOn(performance, 'now').mockImplementation(() => fakeNow)
})
afterEach(() => vi.restoreAllMocks())
const advance = (s: number) => (fakeNow += s * 1000)

describe('ClipClock following the live backend', () => {
  it('sends pause and resume to the backend and freezes where it is when it says so', () => {
    const clock = new ClipClock(600, 60_000)
    const remote = { pause: vi.fn(async () => {}), resume: vi.fn(async () => {}) }
    clock.setRemote(remote)
    clock.follow(42)
    expect(clock.live).toBe(true)
    advance(1.5)
    clock.toggle()
    expect(remote.pause).toHaveBeenCalledOnce()
    expect(clock.isPlaying()).toBe(true) // still running until the server confirms

    clock.follow(43, true) // the server held at 43 s; we are at 43.5 s and stay there
    expect(clock.isPlaying()).toBe(false)
    advance(5)
    expect(clock.now()).toBeCloseTo(43.5, 6)

    clock.toggle()
    expect(remote.resume).toHaveBeenCalledOnce()
    clock.follow(43, false)
    expect(clock.isPlaying()).toBe(true)
    expect(clock.now()).toBeCloseTo(43.5, 6) // resumes from the same instant, no jump
  })

  it('closes small gaps by running slightly fast or slow, never by jumping', () => {
    const clock = new ClipClock(600, 60_000)
    clock.follow(100)
    const seek = clock.getSnapshot().seekId
    advance(1)
    clock.follow(102) // server 1 s ahead
    expect(clock.now()).toBeCloseTo(101, 6) // continuous
    advance(1)
    expect(clock.now()).toBeGreaterThan(102) // catching up: faster than real time…
    expect(clock.now()).toBeLessThanOrEqual(102.1 + 1e-9) // …but at most 10 % faster
    clock.follow(100) // server now behind
    advance(1)
    expect(clock.now() - 102.1).toBeLessThan(1) // slower than real time
    expect(clock.now() - 102.1).toBeGreaterThanOrEqual(0.9 - 1e-9)
    expect(clock.getSnapshot().seekId).toBe(seek)
  })

  it('measures the gap the short way round the loop wrap', () => {
    const clock = new ClipClock(600, 60_000)
    clock.follow(599.5)
    const seek = clock.getSnapshot().seekId
    advance(0.4)
    clock.follow(0.2) // the server wrapped: 0.3 s ahead of us, not 599 s behind
    expect(clock.getSnapshot().seekId).toBe(seek)
    expect(clock.now()).toBeCloseTo(599.9, 6)
  })

  it('re-syncs at once only when more than 5 s out', () => {
    const clock = new ClipClock(600, 60_000)
    clock.follow(10)
    const seek = clock.getSnapshot().seekId
    clock.follow(14.9)
    expect(clock.getSnapshot().seekId).toBe(seek)
    clock.follow(30)
    expect(clock.getSnapshot().seekId).toBe(seek + 1)
    expect(clock.now()).toBe(30)
  })

  it('keeps seek disabled live and does not pause locally', () => {
    const clock = new ClipClock(600, 60_000)
    clock.follow(100, true)
    clock.seek(10)
    clock.play()
    expect(clock.now()).toBe(100)
    expect(clock.isPlaying()).toBe(false)
  })
})

describe('ClipClock live pause button while a request is pending', () => {
  it('a second click reverses the pending request instead of repeating it', async () => {
    const clock = new ClipClock(600, 60_000)
    let release: () => void = () => {}
    const remote = {
      pause: vi.fn(() => new Promise<void>((r) => (release = r))),
      resume: vi.fn(async () => {}),
    }
    clock.setRemote(remote)
    clock.follow(10)
    clock.toggle() // pause, still waiting for the backend
    clock.toggle() // the viewer changes their mind
    expect(remote.pause).toHaveBeenCalledOnce()
    expect(remote.resume).toHaveBeenCalledOnce()
    release()
    await Promise.resolve()
  })
})
