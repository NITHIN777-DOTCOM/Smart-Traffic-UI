/**
 * Where the floating "Why PPO?" panel (or its pill) sits: its top-left corner in the viewport.
 * The pill and the open panel share it, so collapsing leaves the pill where the panel's header was
 * and opening puts the panel where the pill was. Remembered in localStorage (best effort).
 *
 * The stored spot is what the user chose; clamping into the viewport is applied when it is drawn
 * (the open panel is taller than the pill), so a nudge to fit never moves the remembered spot.
 */
export interface Spot {
  left: number
  top: number
}

const POS_KEY = 'stc.whyPpo.spot'
/** Keep at least this much of a gap to the viewport edge. */
const EDGE = 8

export function loadSpot(): Spot | null {
  try {
    const raw = localStorage.getItem(POS_KEY)
    if (!raw) return null
    const p = JSON.parse(raw) as Partial<Spot>
    return Number.isFinite(p.left) && Number.isFinite(p.top) ? { left: p.left!, top: p.top! } : null
  } catch {
    return null // storage blocked or garbage: use the default position
  }
}

export function saveSpot(p: Spot | null): void {
  try {
    if (p) localStorage.setItem(POS_KEY, JSON.stringify({ left: Math.round(p.left), top: Math.round(p.top) }))
    else localStorage.removeItem(POS_KEY)
  } catch {
    // not remembered; still applies for this page load
  }
}

/** The viewport the fixed element lives in (without the scrollbar). */
export function viewport(): { w: number; h: number } {
  return { w: document.documentElement.clientWidth, h: window.innerHeight }
}

/** Keep an element of size w × h fully inside the viewport. */
export function clampSpot(p: Spot, w: number, h: number, vp = viewport()): Spot {
  return {
    left: Math.min(Math.max(EDGE, p.left), Math.max(EDGE, vp.w - w - EDGE)),
    top: Math.min(Math.max(EDGE, p.top), Math.max(EDGE, vp.h - h - EDGE)),
  }
}

/** The spot an element currently occupies (e.g. its default CSS position, before any drag). */
export function spotOf(el: HTMLElement): Spot {
  const r = el.getBoundingClientRect()
  return { left: r.left, top: r.top }
}

export const sameSpot = (a: Spot | null, b: Spot | null) =>
  a === b || (!!a && !!b && Math.abs(a.left - b.left) < 0.5 && Math.abs(a.top - b.top) < 0.5)
