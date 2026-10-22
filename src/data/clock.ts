/**
 * Shared playback clock for the 10-minute demo clips. The three videos, the
 * decision timeline and the junction animation all read time from here.
 * With the live backend it follows the server's clip time (`follow`) and the
 * viewer cannot pause or seek it.
 */
/** Following the server: a gap larger than this is a jump (hard-sync the videos), not drift. */
const FOLLOW_JUMP_S = 2

export interface ClockSnapshot {
  t: number
  playing: boolean
  /** Increments on every seek so followers can hard-sync. */
  seekId: number
  /** Following the live backend's clip time. */
  live: boolean
}

export class ClipClock {
  private length: number
  private base = 0
  private startedAt = performance.now()
  private playing = true
  private seekId = 0
  private following = false
  private snap: ClockSnapshot
  private listeners = new Set<() => void>()

  constructor(duration: number, tickMs = 200) {
    this.length = duration
    this.snap = this.read()
    setInterval(() => this.emit(), tickMs)
  }

  /** Clip length in seconds. */
  get duration(): number {
    return this.length
  }

  /** Adopt the recorded clip's real length (from the data files), keeping the position. */
  setDuration(duration: number): void {
    if (!(duration > 0) || duration === this.length) return
    const t = Math.min(this.now(), duration - 0.01)
    this.length = duration
    this.base = t
    this.startedAt = performance.now()
    this.emit()
  }

  /** Current clip time in seconds, wrapping at the end of the clip. */
  now(): number {
    if (!this.playing) return this.base
    return (this.base + (performance.now() - this.startedAt) / 1000) % this.duration
  }

  isPlaying(): boolean {
    return this.playing
  }

  /** True while the clock follows the live backend. */
  get live(): boolean {
    return this.following
  }

  /**
   * Live: the server says its clip is at `t` now. Small differences are absorbed silently;
   * a jump (start, loop restart, reconnect) counts as a seek so the videos hard-sync.
   */
  follow(t: number): void {
    const jump = !this.following || Math.abs(this.now() - t) > FOLLOW_JUMP_S
    this.following = true
    this.playing = true
    this.base = Math.min(Math.max(t, 0), this.duration - 0.01)
    this.startedAt = performance.now()
    if (jump) {
      this.seekId++
      this.emit()
    }
  }

  play(): void {
    if (this.following || this.playing) return
    this.startedAt = performance.now()
    this.playing = true
    this.emit()
  }

  pause(): void {
    if (this.following || !this.playing) return
    this.base = this.now()
    this.playing = false
    this.emit()
  }

  toggle(): void {
    if (this.playing) this.pause()
    else this.play()
  }

  seek(t: number): void {
    if (this.following) return
    this.base = Math.min(Math.max(t, 0), this.duration - 0.01)
    this.startedAt = performance.now()
    this.seekId++
    this.emit()
  }

  subscribe = (cb: () => void): (() => void) => {
    this.listeners.add(cb)
    return () => this.listeners.delete(cb)
  }

  getSnapshot = (): ClockSnapshot => this.snap

  private read(): ClockSnapshot {
    return { t: this.now(), playing: this.playing, seekId: this.seekId, live: this.following }
  }

  private emit(): void {
    this.snap = this.read()
    this.listeners.forEach((cb) => cb())
  }
}
