/**
 * Where the floating "Why PPO?" panel (or its pill) sits: distances from the viewport's right and
 * bottom edges, so the pill and the open panel share the same corner. Remembered in localStorage
 * (best effort) and always clamped inside the viewport.
 */
export interface Corner {
  right: number
  bottom: number
}

const POS_KEY = 'stc.whyPpo.pos'
/** Keep at least this much of a gap to the viewport edge. */
const EDGE = 8

export function loadCorner(): Corner | null {
  try {
    const raw = localStorage.getItem(POS_KEY)
    if (!raw) return null
    const p = JSON.parse(raw) as Partial<Corner>
    return Number.isFinite(p.right) && Number.isFinite(p.bottom) ? { right: p.right!, bottom: p.bottom! } : null
  } catch {
    return null // storage blocked or garbage: use the default position
  }
}

export function saveCorner(p: Corner | null): void {
  try {
    if (p) localStorage.setItem(POS_KEY, JSON.stringify({ right: Math.round(p.right), bottom: Math.round(p.bottom) }))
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
export function clampCorner(p: Corner, w: number, h: number, vp = viewport()): Corner {
  const maxRight = Math.max(EDGE, vp.w - w - EDGE)
  const maxBottom = Math.max(EDGE, vp.h - h - EDGE)
  return {
    right: Math.min(Math.max(EDGE, p.right), maxRight),
    bottom: Math.min(Math.max(EDGE, p.bottom), maxBottom),
  }
}

/** The corner an element currently occupies (its default CSS position, before any drag). */
export function cornerOf(el: HTMLElement, vp = viewport()): Corner {
  const r = el.getBoundingClientRect()
  return { right: vp.w - r.right, bottom: vp.h - r.bottom }
}

export const sameCorner = (a: Corner | null, b: Corner | null) =>
  a === b || (!!a && !!b && Math.abs(a.right - b.right) < 0.5 && Math.abs(a.bottom - b.bottom) < 0.5)
