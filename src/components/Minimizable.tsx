import { useState, type ReactNode } from 'react'

const KEY = 'st:minimized:'

function read(id: string): boolean {
  try {
    return localStorage.getItem(KEY + id) === '1'
  } catch {
    return false
  }
}

function write(id: string, on: boolean): void {
  try {
    if (on) localStorage.setItem(KEY + id, '1')
    else localStorage.removeItem(KEY + id)
  } catch {
    // Storage unavailable (private window): the choice lasts until reload.
  }
}

/**
 * Wraps one result card with a small minimize button. Minimized, the card shrinks to a one-line
 * bar with its title and a restore button. The choice is remembered in this browser.
 */
export function Minimizable({
  id,
  title,
  children,
  className,
}: {
  id: string
  title: string
  children: ReactNode
  className?: string
}) {
  const [min, setMin] = useState(() => read(id))
  const toggle = (on: boolean) => {
    setMin(on)
    write(id, on)
  }

  if (min) {
    return (
      <div className={`card minimized${className ? ` ${className}` : ''}`}>
        <span className="minimized-title">{title}</span>
        <button
          type="button"
          className="min-btn"
          aria-label={`Show ${title}`}
          title="Show"
          onClick={() => toggle(false)}
        >
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            aria-hidden="true"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
      </div>
    )
  }
  return (
    <div className={`minimizable${className ? ` ${className}` : ''}`}>
      {children}
      <button
        type="button"
        className="min-btn min-btn-float"
        aria-label={`Minimize ${title}`}
        title="Minimize"
        onClick={() => toggle(true)}
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          aria-hidden="true"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
        >
          <path d="M5 12h14" />
        </svg>
      </button>
    </div>
  )
}
