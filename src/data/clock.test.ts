import { describe, expect, it, vi } from 'vitest'
import { ClipClock } from './clock'

describe('ClipClock following the live backend', () => {
  it('sends pause and resume to the backend and freezes only when it says so', async () => {
    const clock = new ClipClock(600, 60_000)
    const remote = { pause: vi.fn(async () => {}), resume: vi.fn(async () => {}) }
    clock.setRemote(remote)
    clock.follow(42)
    expect(clock.live).toBe(true)
    expect(clock.isPlaying()).toBe(true)

    clock.toggle()
    expect(remote.pause).toHaveBeenCalledOnce()
    expect(clock.isPlaying()).toBe(true) // still running until the server confirms

    clock.follow(43.5, true) // the server's answer: held at 43.5 s
    expect(clock.isPlaying()).toBe(false)
    await new Promise((r) => setTimeout(r, 30))
    expect(clock.now()).toBe(43.5)

    clock.toggle()
    expect(remote.resume).toHaveBeenCalledOnce()
    clock.follow(43.5, false)
    expect(clock.isPlaying()).toBe(true)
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
