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
  /**
   * Live Junction animation. Only the look is random (spawn gaps, speeds, vehicle types,
   * turns, lateral offset); queue lengths and vehicle counts follow the data.
   * Same seed → same animation. `?seed=N` overrides it; `?debug` shows a reshuffle control.
   */
  traffic: {
    seed: 42,
    /** Relative share of each vehicle type. */
    mix: { car: 40, bike: 20, scooter: 15, auto: 12, bus: 7, lorry: 6 },
    /** Share of turning vehicles per approach (the rest go straight; South has no straight). */
    turnShare: { west: 0.3, east: 0.3, south: 0.5 },
    /** Cruise speed varies by ± this fraction per vehicle. */
    speedJitter: 0.15,
  },
} as const

export type ChartBinS = (typeof UI_CONFIG.chartBinOptions)[number]
