import { useSyncExternalStore } from 'react'
import { dataSourceKind } from '../data'
import { backendState } from '../data/api/ApiDataSource'

/** "Backend offline" notice while the live backend cannot be reached (it keeps retrying). */
export function BackendBanner() {
  const state = useSyncExternalStore(backendState.subscribe, backendState.get)
  if (dataSourceKind !== 'api' || state !== 'offline') return null
  return (
    <div className="backend-banner" role="alert">
      <strong>Backend offline:</strong> start it with <code>bridge/run_live.ps1</code>. Reconnecting automatically…
    </div>
  )
}
