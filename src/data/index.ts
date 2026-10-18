import { ApiDataSource } from './api/ApiDataSource'
import { ClipClock } from './clock'
import { MockDataSource } from './mock/MockDataSource'
import { CLIP_S } from './mock/sim'
import { DATA_ROOT, type NodeDef } from './nodes'
import { StaticDataSource } from './static/StaticDataSource'
import type { DataSource } from './types'

export * from './types'

/**
 * One clock for the whole app: videos, decisions, the junction animation and the network
 * map follow it. The static source resets its length to the recorded clip's (run_info.json).
 */
export const clock = new ClipClock(CLIP_S)

export type DataSourceKind = 'static' | 'mock' | 'api'

const requested = import.meta.env.VITE_DATA_SOURCE
/** `static` (recorded runs in public/data/) unless VITE_DATA_SOURCE says `mock` or `api`. */
export const dataSourceKind: DataSourceKind = requested === 'api' || requested === 'mock' ? requested : 'static'

const sources = new Map<string, DataSource>()

/** The data source behind one live node, created once and shared by every page. */
export function sourceFor(node: NodeDef): DataSource {
  let s = sources.get(node.id)
  if (!s) {
    if (dataSourceKind === 'api') s = new ApiDataSource(node.apiBaseUrl)
    else if (dataSourceKind === 'mock') s = new MockDataSource(clock, node.id)
    else {
      if (!node.dataDir) throw new Error(`${node.id} has no data folder (planned node)`)
      s = new StaticDataSource(clock, `${DATA_ROOT}${node.dataDir}`, node.id)
    }
    sources.set(node.id, s)
  }
  return s
}
