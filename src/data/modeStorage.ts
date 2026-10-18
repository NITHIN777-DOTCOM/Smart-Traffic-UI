import { UI_CONFIG } from '../config/ui'
import { MODES, type Mode } from './types'

/** Remembered mode for one data source + node. Storage can be blocked: never throws. */
export function loadMode(scope: string, fallback: Mode = 'ppo'): Mode {
  try {
    const m = localStorage.getItem(`${UI_CONFIG.modeStorageKey}.${scope}`)
    if (m && (MODES as readonly string[]).includes(m)) return m as Mode
  } catch {
    // Private window, blocked site data, previews: fall back to the default.
  }
  return fallback
}

export function saveMode(scope: string, m: Mode): void {
  try {
    localStorage.setItem(`${UI_CONFIG.modeStorageKey}.${scope}`, m)
  } catch {
    // Not persisted; the mode still applies for this page load.
  }
}
