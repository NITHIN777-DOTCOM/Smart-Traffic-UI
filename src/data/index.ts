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
/**
 * `api` (the live backend, bridge/run_live.ps1) unless VITE_DATA_SOURCE says `static`
 * (recorded runs in public/data/) or `mock`.
 */
export const dataSourceKind: DataSourceKind = requested === 'static' || requested === 'mock' ? requested : 'api'

/**
 * Live UI: the Pi build (live backend) and its preview. Shows only what the model computes while
 * running: no saved SUMO results, no "Why PPO?" panel, no simulated hardware page.
 */
export const liveUi = dataSourceKind === 'api' || import.meta.env.VITE_PREVIEW === '1'

const sources = new Map<string, DataSource>()

/** The data source behind one live node, created once and shared by every page. */
export function sourceFor(node: NodeDef): DataSource {
  let s = sources.get(node.id)
  if (!s) {
    if (dataSourceKind === 'mock') s = new MockDataSource(clock, node.id)
    else {
      if (!node.dataDir) throw new Error(`${node.id} has no data folder (planned node)`)
      // The live source reads its run data from the backend; only the Why PPO? panel reads the saved SUMO file.
      s =
        dataSourceKind === 'api'
          ? new ApiDataSource(clock, node.apiBaseUrl, `${DATA_ROOT}${node.dataDir}`)
          : new StaticDataSource(clock, `${DATA_ROOT}${node.dataDir}`, node.id)
    }
    sources.set(node.id, s)
  }
  return s
}
