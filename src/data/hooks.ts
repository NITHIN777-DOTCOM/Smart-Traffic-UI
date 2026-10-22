import { useEffect, useState, useSyncExternalStore } from 'react'
import { clock } from './index'
import { useMode } from './modeContext'
import { useNode } from './nodeContext'
import type { Decision, DeviceStatus, Evidence, Metrics, MetricsRange, Mode, ModeChange } from './types'

export { useMode, useNode }

export function useClock() {
  return useSyncExternalStore(clock.subscribe, clock.getSnapshot)
}

/** Fetches `load()` on mount, whenever `key` changes, and every `pollMs` if given. */
function useResource<T>(load: () => Promise<T>, key: unknown, pollMs?: number) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    const run = () =>
      load().then(
        (d) => live && (setData(d), setError(null)),
        (e: Error) => live && setError(e.message),
      )
    run()
    const id = pollMs ? setInterval(run, pollMs) : undefined
    return () => {
      live = false
      clearInterval(id)
    }
    // `load` is a fresh closure each render; `key` is the real dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, pollMs])
  return { data, error }
}

export function useStatus() {
  const { version } = useMode()
  const { source } = useNode()
  return useResource<DeviceStatus>(() => source.getStatus(), version, 5000)
}

export function useModeHistory() {
  const { version } = useMode()
  const { source } = useNode()
  return useResource<ModeChange[]>(() => source.getModeHistory(), version)
}

export function useMetrics(range: MetricsRange) {
  const { source } = useNode()
  return useResource<Metrics>(() => source.getMetrics(range), range)
}

/** Recorded-run provenance and results (static and live sources; null for mock). Live: re-fetched as it fills up. */
export function useEvidence() {
  const { source } = useNode()
  return useResource<Evidence | null>(() => source.getEvidence(), source, source.evidencePollMs)
}

/** Which modes this node can run (LQF is off until its replay exists). */
export function useAvailableModes() {
  const { source } = useNode()
  return useResource<Record<Mode, boolean>>(() => source.getAvailableModes(), source)
}

export function useDecision(): Decision | null {
  const { source } = useNode()
  const [decision, setDecision] = useState<Decision | null>(null)
  useEffect(() => source.subscribeDecisions(setDecision), [source])
  return decision
}
