import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { ModeContext } from './modeContext'
import { useNode } from './nodeContext'
import type { Mode } from './types'

export function ModeProvider({ children }: { children: ReactNode }) {
  const { source } = useNode()
  const [mode, setModeState] = useState<Mode | null>(null)
  const [pending, setPending] = useState<Mode | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [version, setVersion] = useState(0)

  useEffect(() => {
    source.getMode().then(setModeState, (e: Error) => setError(e.message))
    // Another view (e.g. the Why PPO? panel's provider) may switch the same source.
    return source.onModeChange((m) => {
      setModeState(m)
      setVersion((v) => v + 1)
    })
  }, [source])

  const setMode = useCallback(
    async (m: Mode) => {
      setPending(m)
      setError(null)
      try {
        setModeState(await source.setMode(m))
        setVersion((v) => v + 1)
      } catch (e) {
        setError((e as Error).message)
      } finally {
        setPending(null)
      }
    },
    [source],
  )

  return (
    <ModeContext.Provider value={{ mode, pending, error, setMode, version }}>{children}</ModeContext.Provider>
  )
}
