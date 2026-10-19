import { useEffect, useState } from 'react'
import { UI_CONFIG } from '../config/ui'
import type { Arm } from './types'

/** An arm on either end of a neighbour link: planned junctions may have a North arm. */
export type LinkArm = Arm | 'north'

/** Root of the static data: nodes.json plus one folder per live node. */
export const DATA_ROOT = import.meta.env.VITE_STATIC_DATA_URL ?? `${import.meta.env.BASE_URL}data/`

export type NodeStatus = 'live' | 'planned'

export interface Neighbour {
  id: string
  /** This node's arm that leads to the neighbour. */
  viaArm: LinkArm
  /** The neighbour's arm at the other end. */
  theirArm: LinkArm
}

export interface NodeDef {
  id: string
  name: string
  description: string
  status: NodeStatus
  /** Grid units: x to the right, y down. */
  position: { x: number; y: number }
  arms: Arm[]
  /** Folder under the data root with this node's recorded runs; null for a planned node. */
  dataDir: string | null
  neighbours: Neighbour[]
  /** Optional Pi gateway for this node (VITE_DATA_SOURCE=api). */
  apiBaseUrl?: string
}

export interface Network {
  name: string
  defaultNode: string
  links: { label: string; status: string }
  nodes: NodeDef[]
}

export interface Link {
  a: NodeDef
  aArm: LinkArm
  b: NodeDef
  bArm: LinkArm
}

let cached: Promise<Network> | null = null

/** nodes.json, fetched once. */
export function loadNetwork(): Promise<Network> {
  if (!cached) {
    cached = fetch(`${DATA_ROOT}${UI_CONFIG.nodesFile}`).then(async (res) => {
      if (!res.ok) throw new Error(`Could not load ${UI_CONFIG.nodesFile}: ${res.status}`)
      return (await res.json()) as Network
    })
    cached.catch(() => {
      cached = null // allow a retry on the next call
    })
  }
  return cached
}

/** Every neighbour pair once, from the nodes' neighbour lists. */
export function networkLinks(net: Network): Link[] {
  const byId = new Map(net.nodes.map((n) => [n.id, n]))
  const seen = new Set<string>()
  const out: Link[] = []
  for (const a of net.nodes) {
    for (const nb of a.neighbours) {
      const b = byId.get(nb.id)
      const key = [a.id, b?.id].sort().join('|')
      if (!b || seen.has(key)) continue
      seen.add(key)
      out.push({ a, aArm: nb.viaArm, b, bArm: nb.theirArm })
    }
  }
  return out
}

export function useNetwork(): { network: Network | null; error: string | null } {
  const [network, setNetwork] = useState<Network | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    loadNetwork().then(
      (n) => live && setNetwork(n),
      (e: Error) => live && setError(e.message),
    )
    return () => {
      live = false
    }
  }, [])
  return { network, error }
}

/** "J1 · Chennai T-junction", or just "J0" when a node has no name of its own yet. */
export function nodeTitle(n: NodeDef): string {
  return n.name && n.name !== n.id ? `${n.id} · ${n.name}` : n.id
}

/** public/data/map.json: the illustrative "holographic" city drawn on the network page and behind the node pages. */
export interface MapLayout {
  label: string
  viewBox: [number, number, number, number]
  river: { width: number; points: [number, number][] }
  /** The 3–5 glowing main roads. */
  mainRoads: { id: string; width: number; points: [number, number][] }[]
  /**
   * Dense street fabric, generated: a jittered, warped lattice (`spacing` units apart) whose links
   * are kept with probability `keep`, plus occasional diagonals, so the blocks are irregular.
   */
  streets: { seed: number; spacing: number; jitter: number; warp: number; keep: number; diagonal: number }
  /** Warm city-light dots scattered along the streets. */
  lights: { seed: number; count: number }
  pins: { node: string; x: number; y: number; shape?: string }[]
}

let mapCached: Promise<MapLayout> | null = null

export function loadMap(): Promise<MapLayout> {
  if (!mapCached) {
    mapCached = fetch(`${DATA_ROOT}${UI_CONFIG.mapFile}`).then(async (res) => {
      if (!res.ok) throw new Error(`Could not load ${UI_CONFIG.mapFile}: ${res.status}`)
      return (await res.json()) as MapLayout
    })
    mapCached.catch(() => {
      mapCached = null
    })
  }
  return mapCached
}

export function useMapLayout(): { map: MapLayout | null; error: string | null } {
  const [map, setMap] = useState<MapLayout | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    loadMap().then(
      (m) => live && setMap(m),
      (e: Error) => live && setError(e.message),
    )
    return () => {
      live = false
    }
  }, [])
  return { map, error }
}
