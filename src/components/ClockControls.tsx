import { clock } from '../data'
import { useClock } from '../data/hooks'
import { formatClock } from '../data/signals'

/**
 * Play/pause and the time readout for the shared clip clock. Live, the clock follows the
 * backend: the button pauses the model loop on the server (videos, decisions and signal
 * timers freeze together) and the readout shows the server's clip time.
 */
export function ClockControls() {
  const snap = useClock()
  return (
    <div className="clock-row">
      <button
        type="button"
        className="btn-icon"
        aria-label={
          snap.live ? (snap.playing ? 'Pause the live model' : 'Resume the live model') : snap.playing ? 'Pause playback' : 'Play'
        }
        title={snap.live ? 'Pauses the model on the backend: feeds, decisions and signals freeze together' : undefined}
        onClick={() => clock.toggle()}
      >
        {snap.playing ? (
          <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
            <rect x="3" y="2" width="4" height="14" rx="1" fill="var(--text)" />
            <rect x="11" y="2" width="4" height="14" rx="1" fill="var(--text)" />
          </svg>
        ) : (
          <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
            <path d="M4 2.5v13a1 1 0 0 0 1.5.86l11-6.5a1 1 0 0 0 0-1.72l-11-6.5A1 1 0 0 0 4 2.5Z" fill="var(--text)" />
          </svg>
        )}
      </button>
      <span className="time-readout num">
        {snap.live && <span className="live-label">{snap.playing ? 'LIVE' : 'PAUSED'}</span>}
        {formatClock(snap.t)} / {formatClock(clock.duration)}
      </span>
    </div>
  )
}

/** Seek bar for the shared clip clock; every view follows it. Disabled live (the backend owns the clock). */
export function ClockScrub({ label = 'Seek the clip' }: { label?: string }) {
  const snap = useClock()
  return (
    <label className="scrub">
      <span className="visually-hidden">{label}</span>
      <input
        type="range"
        min={0}
        max={clock.duration}
        step={1}
        value={Math.floor(snap.t)}
        disabled={snap.live}
        onChange={(e) => clock.seek(Number(e.target.value))}
      />
    </label>
  )
}
