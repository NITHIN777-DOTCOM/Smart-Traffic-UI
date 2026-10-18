import { createContext, useContext } from 'react'
import type { NodeDef } from './nodes'
import type { DataSource } from './types'

export interface NodeState {
  node: NodeDef
  source: DataSource
}

export const NodeContext = createContext<NodeState | null>(null)

/** The live junction the current view belongs to, and its data source. */
export function useNode(): NodeState {
  const ctx = useContext(NodeContext)
  if (!ctx) throw new Error('useNode must be used inside <NodeProvider>')
  return ctx
}
