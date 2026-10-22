/**
 * Shared playback clock for the 10-minute demo clips. The three videos, the
 * decision timeline and the junction animation all read time from here.
 * With the live backend it follows the server's clip time (`follow`): pause and play
 * go to the server (which holds the model loop itself), and seeking is disabled.
 *
 * Live, the clock never jumps for small differences: it keeps running on its own and the
 * server's clip time only nudges its rate (at most ±MAX_SKEW), so everything drawn from it
 * moves smoothly. Only a gap over HARD_SYNC_S (start-up, a long outage) re-syncs at once.
 */
/** Live: a gap to the server's clip time larger than this is re-synced at once (a seek). */
const HARD_SYNC_S = 5
/** Live drift correction: rate change per second of gap, and its limit (0.1 = ±10 %). */
const DRIFT_GAIN = 0.1
const MAX_SKEW = 0.1

/** Live: asks the backend to hold or release its loop (the clock then follows its answer). */
export interface RemoteControl {
  pause(): Promise<void>
  resume(): Promise<void>
}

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
  /** Live: playback rate while closing a gap to the server (1 = real time). */
  private rate = 1
  private remote: RemoteControl | null = null
  /** Live: the state the last pause/resume request asked for, until it is answered. */
  private remoteWantsPlaying: boolean | null = null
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
    return (this.base + (this.rate * (performance.now() - this.startedAt)) / 1000) % this.duration
  }

  isPlaying(): boolean {
    return this.playing
  }

  /** True while the clock follows the live backend. */
  get live(): boolean {
    return this.following
  }

  /**
   * Live: the server says its clip is at `t` now, running or paused. The clock carries on
   * from where it is and closes the gap by running slightly fast or slow; pausing freezes it
   * exactly where it is. Only the first call, or a gap over HARD_SYNC_S, jumps (a seek).
   */
  follow(t: number, paused = false): void {
    const target = Math.min(Math.max(t, 0), this.duration - 0.01)
    // Signed gap, the short way round the loop: server at 0:01 and us at 9:59 is +2 s.
    const half = this.duration / 2
    const gap = ((((target - this.now()) % this.duration) + this.duration + half) % this.duration) - half
    const wasPlaying = this.playing
    if (!this.following || Math.abs(gap) > HARD_SYNC_S) {
      this.following = true
      this.base = target
      this.rate = 1
      this.seekId++
    } else {
      this.base = this.now()
      this.rate = paused ? 1 : 1 + Math.max(-MAX_SKEW, Math.min(MAX_SKEW, gap * DRIFT_GAIN))
    }
    this.startedAt = performance.now()
    this.playing = !paused
    if (this.snap.seekId !== this.seekId || wasPlaying !== this.playing) this.emit()
  }

  /** Live: where the pause button sends its requests. */
  setRemote(remote: RemoteControl | null): void {
    this.remote = remote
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
    if (this.following) {
      // The backend holds or releases the model loop; its reply moves this clock. A click while
      // a request is still on its way reverses that request, not the state shown before it.
      const pause = this.remoteWantsPlaying ?? this.playing
      this.remoteWantsPlaying = !pause
      const done = () => {
        if (this.remoteWantsPlaying === !pause) this.remoteWantsPlaying = null
      }
      void (pause ? this.remote?.pause() : this.remote?.resume())?.then(done, done)
      return
    }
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
