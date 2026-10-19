import { ARMS, formatClock } from './signals'
import type { Arm, SeriesPoint } from './types'

export type BinField = 'vehicles' | 'queueNormalised'

export interface Bin {
  /** Bin start and end, clip seconds. */
  t0: number
  t1: number
  label: string
  /** Mean per arm over the 5 s series points inside the bin; null = not drawn yet. */
  west: number | null
  east: number | null
  south: number | null
  /** Series points averaged into the bin. */
  n: number
}

/** Every bin of the clip: the 5 s series grouped into `binS` windows, mean per arm. */
export function binSeries(series: SeriesPoint[], field: BinField, binS: number, clipS: number): Bin[] {
  const count = Math.ceil(clipS / binS - 1e-9)
  const sums = Array.from({ length: count }, () => ({ west: 0, east: 0, south: 0, n: 0 }))
  for (const p of series) {
    const i = Math.floor(p.t / binS + 1e-9)
    if (i < 0 || i >= count) continue
    for (const a of ARMS) sums[i][a] += p[field][a]
    sums[i].n++
  }
  return sums.map((s, i) => {
    const t0 = i * binS
    const mean = (a: Arm) => (s.n ? Math.round((s[a] / s.n) * 1000) / 1000 : null)
    return { t0, t1: Math.min(clipS, t0 + binS), label: formatClock(t0), west: mean('west'), east: mean('east'), south: mean('south'), n: s.n }
  })
}

/** Bins whose window has fully elapsed by clip time `t` (all of them when `t` is null). */
export function completedBins(t: number | null, binS: number, total: number): number {
  if (t === null) return total
  return Math.min(total, Math.floor((t + 1e-6) / binS))
}

/** The same bins with every bin after `visible` blanked, so the axis keeps the whole clip. */
export function revealBins(bins: Bin[], visible: number): Bin[] {
  return bins.map((b, i) => (i < visible ? b : { ...b, west: null, east: null, south: null }))
}

/** A stable y axis for the whole clip: a "nice" max and 4-5 evenly spaced ticks. */
export function niceAxis(bins: Bin[]): { max: number; ticks: number[] } {
  const peak = Math.max(0, ...bins.flatMap((b) => [b.west ?? 0, b.east ?? 0, b.south ?? 0]))
  if (peak <= 0) return { max: 1, ticks: [0, 0.25, 0.5, 0.75, 1] }
  const raw = peak / 4
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw)!
  const max = Math.ceil(peak / step - 1e-9) * step
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, i) => Math.round(i * step * 1e6) / 1e6)
  return { max, ticks }
}

export interface UpToNow {
  /** Mean per arm over the series points from 0:00 to `until`; null before the first point. */
  west: number | null
  east: number | null
  south: number | null
  n: number
  until: number
}

/** How many series points have `t <= time` (the series is sorted by t). */
export function pointsUpTo(series: SeriesPoint[], time: number): number {
  let n = 0
  while (n < series.length && series[n].t <= time + 1e-6) n++
  return n
}

/** Mean per arm over the first `count` series points: the "Up to now" group. */
export function meanUpTo(series: SeriesPoint[], field: BinField, count: number): UpToNow {
  const pts = series.slice(0, count)
  const mean = (a: Arm) =>
    pts.length ? Math.round((pts.reduce((s, p) => s + p[field][a], 0) / pts.length) * 1000) / 1000 : null
  return { west: mean('west'), east: mean('east'), south: mean('south'), n: pts.length, until: pts.length ? pts[pts.length - 1].t : 0 }
}
