import { useState } from 'react'
import { clock, dataSourceKind } from '../data'
import { useNode } from '../data/hooks'

const PREVIEW = import.meta.env.VITE_PREVIEW === '1'

/**
 * Restart the PPO model and the clips from 0:00 without the terminal.
 * Live backend: POST /api/reset (fresh model, same mode), then the page reloads.
 * Recorded replay / preview: rewinds the shared clock to 0:00.
 */
export function ResetButton() {
  const { node } = useNode()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const live = dataSourceKind === 'api' && !PREVIEW

  const reset = async () => {
    if (!live) {
      clock.seek(0)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const base = (node.apiBaseUrl ?? import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
      const r = await fetch(`${base}/api/reset`, { method: 'POST' })
      if (!r.ok) {
        const body = (await r.json().catch(() => null)) as { detail?: string } | null
        throw new Error(body?.detail ?? `HTTP ${r.status}`)
      }
      window.location.reload()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }

  return (
    <span className="reset-wrap">
      <button type="button" className="btn reset-btn" onClick={reset} disabled={busy} title="Restart the model and the videos from 0:00">
        <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 12a9 9 0 1 0 3-6.7" />
          <path d="M3 4v5h5" />
        </svg>
        {busy ? 'Restarting…' : 'Reset'}
      </button>
      {error && (
        <span className="error-text reset-error" role="alert">
          Reset failed: {error}
        </span>
      )}
    </span>
  )
}
