import { useMemo } from 'react'
import type { ReactNode } from 'react'
import { sourceFor } from './index'
import { ModeProvider } from './ModeProvider'
import { NodeContext } from './nodeContext'
import type { NodeDef } from './nodes'

/** Scopes everything below to one live node: its data source and its selected mode. */
export function NodeProvider({ node, children }: { node: NodeDef; children: ReactNode }) {
  const value = useMemo(() => ({ node, source: sourceFor(node) }), [node])
  return (
    <NodeContext.Provider value={value}>
      <ModeProvider>{children}</ModeProvider>
    </NodeContext.Provider>
  )
}
