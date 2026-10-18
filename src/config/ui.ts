/**
 * UI defaults. Everything here is a setting, not a fact about the data: facts (clip
 * length, decision intervals, the round-robin cycle, seed counts) come from the data files.
 */
export const UI_CONFIG = {
  /** Network definition, relative to the data root. */
  nodesFile: 'nodes.json',
  /** Illustrative city map for the network page (roads, blocks, pin positions). */
  mapFile: 'map.json',
  /** Dashboard per-arm charts: default bin size and the sizes offered, clip seconds. */
  chartBinS: 10,
  chartBinOptions: [5, 10, 30] as const,
  /** Where the per-mode selection is remembered (localStorage, best effort). */
  modeStorageKey: 'stc.mode',
} as const

export type ChartBinS = (typeof UI_CONFIG.chartBinOptions)[number]
