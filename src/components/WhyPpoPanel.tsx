import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { useMatch } from 'react-router-dom'
import { useEvidence, useMode } from '../data/hooks'
import { NodeProvider } from '../data/NodeProvider'
import { useNetwork } from '../data/nodes'
import type { WhyBar, WhyPpo } from '../data/types'
import { clampSpot, loadSpot, sameSpot, saveSpot, spotOf, type Spot } from './floatPosition'
import './whyPpo.css'

const OPEN_KEY = 'stc.whyPpo.open'
/** Pointer travel before a press becomes a drag (a shorter press is a tap/click). */
const DRAG_START_PX = 4
const KEY_STEP = 16
const KEY_STEP_BIG = 64
const NARROW = '(max-width: 640px)'
const MOVE_HELP = 'Drag to move, or use the arrow keys (Shift for bigger steps). Double-click the handle to reset its position.'
const COLOR: Record<WhyBar['key'], string> = { ppo: 'var(--series-ppo)', lqf: 'var(--series-lqf)', fixed: 'var(--series-fixed)' }

function loadOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== '0'
  } catch {
    return true // storage blocked: start open
  }
}

function saveOpen(open: boolean): void {
  try {
    localStorage.setItem(OPEN_KEY, open ? '1' : '0')
  } catch {
    // not remembered; still works for this page load
  }
}

/**
 * Floating "Why PPO?" explainer, rendered once outside the routes so it stays put while
 * pages change. It appears only on a junction's own pages (not on the Network page), follows
 * the junction in the URL and shows only when that junction has recorded results to cite.
 */
export function WhyPpoPanel() {
  const { network } = useNetwork()
  const match = useMatch('/node/:id/*')
  const id = match?.params.id
  const node = id ? network?.nodes.find((n) => n.id === id && n.status === 'live' && n.dataDir) : undefined
  if (!node) return null
  return (
    <NodeProvider node={node}>
      <WhyPpoFloat />
    </NodeProvider>
  )
}

function WhyPpoFloat() {
  const { data: ev } = useEvidence()
  const { mode } = useMode()
  // Live Junction is full of camera feeds, signal heads and the junction itself: the panel starts
  // collapsed there.
  const onLive = useMatch('/node/:id/live') !== null
  const where = `${mode}:${onLive ? 'live' : 'page'}`
  const [saved, setSaved] = useState(loadOpen)
  // A click overrides the automatic state for the mode it was made in.
  const [override, setOverride] = useState<{ where: string; open: boolean } | null>(null)
  const [slide, setSlide] = useState(0)
  const panel = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const pill = useRef<HTMLButtonElement>(null)
  const focusAfter = useRef<'panel' | 'pill' | null>(null)
  // `spot`: where the user put it (stored). `shown`: the same spot clamped into the viewport for
  // the element currently drawn (pill or panel), recomputed after open/collapse and on resize.
  const [spot, setSpot] = useState<Spot | null>(loadSpot)
  const [shown, setShown] = useState<Spot | null>(null)
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW).matches)
  const [menuOpen, setMenuOpen] = useState(false)
  const drag = useRef<{ id: number; x0: number; y0: number; start: Spot; last: Spot; moved: boolean } | null>(null)
  const suppressClick = useRef(false)
  /** Whether the last press began on the drag handle (pointer capture retargets the dblclick to the header). */
  const pressedHandle = useRef(false)

  const why = ev?.simulation.whyPpo
  const auto = mode === 'ppo' && !onLive ? saved : false // LQF / round robin / Live Junction: collapsed to the pill
  const open = override && override.where === where ? override.open : auto

  const toggle = (next: boolean) => {
    setOverride({ where, open: next })
    if (mode === 'ppo' && !onLive) {
      saveOpen(next)
      setSaved(next)
    }
    focusAfter.current = next ? 'panel' : 'pill'
  }

  useEffect(() => {
    if (focusAfter.current === 'panel') heading.current?.focus()
    if (focusAfter.current === 'pill') pill.current?.focus()
    focusAfter.current = null
  }, [open])

  useEffect(() => {
    const mq = window.matchMedia(NARROW)
    const on = () => setNarrow(mq.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])

  // The element being placed: the open panel (not on phones, where it is a bottom sheet) or the pill.
  const target = useCallback((): HTMLElement | null => (open ? (narrow ? null : panel.current) : pill.current), [open, narrow])

  // Draw the remembered spot inside the viewport (after opening/collapsing, as sizes differ, and on
  // resize) without changing the spot itself, so collapsing returns the pill exactly to it.
  useLayoutEffect(() => {
    const fit = () => {
      const el = target()
      const next = el && spot ? clampSpot(spot, el.offsetWidth, el.offsetHeight) : null
      setShown((cur) => (sameSpot(cur, next) ? cur : next))
    }
    fit()
    window.addEventListener('resize', fit)
    return () => window.removeEventListener('resize', fit)
  }, [spot, target])

  // A moved panel no longer needs the pages' right-hand gutter.
  useLayoutEffect(() => {
    const root = document.documentElement
    root.classList.toggle('why-moved', spot !== null)
    return () => root.classList.remove('why-moved')
  }, [spot])

  /** Move the drawn element to `p` (kept inside the viewport); that becomes the remembered spot. */
  const moveTo = (p: Spot, save: boolean): Spot => {
    const el = target()
    const next = el ? clampSpot(p, el.offsetWidth, el.offsetHeight) : p
    setSpot(next)
    setShown(next)
    if (save) saveSpot(next)
    return next
  }

  const resetPosition = () => {
    setSpot(null)
    setShown(null)
    saveSpot(null)
    setMenuOpen(false)
  }

  // Pointer events (mouse, pen and touch): press, move past a few px to drag, release to drop.
  const onPointerDown = (e: ReactPointerEvent<HTMLElement>) => {
    const el = target()
    if (!el || e.button !== 0) return
    // Inside the panel header only the handle and the blank header area start a drag, not its buttons.
    const control = (e.target as HTMLElement).closest('button')
    if (open && control && !control.classList.contains('why-handle')) return
    const start = spotOf(el)
    drag.current = { id: e.pointerId, x0: e.clientX, y0: e.clientY, start, last: start, moved: false }
    pressedHandle.current = !!control
    e.currentTarget.setPointerCapture(e.pointerId)
  }
  const onPointerMove = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current
    if (!d || d.id !== e.pointerId) return
    const dx = e.clientX - d.x0
    const dy = e.clientY - d.y0
    if (!d.moved && Math.hypot(dx, dy) < DRAG_START_PX) return
    d.moved = true
    d.last = moveTo({ left: d.start.left + dx, top: d.start.top + dy }, false)
  }
  const onPointerUp = (e: ReactPointerEvent<HTMLElement>) => {
    const d = drag.current
    if (!d || d.id !== e.pointerId) return
    drag.current = null
    if (d.moved) {
      // A drag is not a click: swallow the click that follows the release.
      suppressClick.current = true
      setTimeout(() => (suppressClick.current = false), 0)
      saveSpot(d.last)
    }
  }
  const dragProps = { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp }

  const onMoveKey = (e: KeyboardEvent<HTMLElement>) => {
    const step = e.shiftKey ? KEY_STEP_BIG : KEY_STEP
    const d = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key]
    const el = target()
    if (!d || !el) return
    e.preventDefault()
    e.stopPropagation() // not the slide arrows
    const from = spotOf(el)
    moveTo({ left: from.left + d[0], top: from.top + d[1] }, true)
  }

  // Close the menu on any press outside it.
  useEffect(() => {
    if (!menuOpen) return
    const close = (e: PointerEvent) => {
      if (!(e.target as HTMLElement).closest('.why-menu-wrap')) setMenuOpen(false)
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [menuOpen])

  // Let pages scroll their last content out from under the open panel.
  useLayoutEffect(() => {
    const root = document.documentElement
    const el = panel.current
    if (!open || !el || !why) {
      root.classList.remove('why-open')
      return
    }
    root.classList.add('why-open')
    const ro = new ResizeObserver(() => root.style.setProperty('--why-h', `${el.offsetHeight}px`))
    ro.observe(el)
    return () => {
      ro.disconnect()
      root.classList.remove('why-open')
    }
  }, [open, why])

  if (!why) return null
  const slides = why.slides
  const go = (i: number) => setSlide((i + slides.length) % slides.length)

  const at = shown ?? spot
  const place = at && !(open && narrow) ? { left: at.left, top: at.top, right: 'auto', bottom: 'auto' } : undefined
  const help = (
    <span id="why-move-help" className="visually-hidden">
      {MOVE_HELP}
    </span>
  )

  if (!open) {
    return (
      <>
        <button
          ref={pill}
          type="button"
          className="why-pill"
          style={place}
          aria-expanded={false}
          aria-controls="why-ppo"
          aria-describedby="why-move-help"
          onClick={() => !suppressClick.current && toggle(true)}
          onKeyDown={onMoveKey}
          {...dragProps}
        >
          <span className="why-pill-dot" aria-hidden="true" />
          Why PPO?
        </button>
        {help}
      </>
    )
  }

  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === 'ArrowRight') go(slide + 1)
    else if (e.key === 'ArrowLeft') go(slide - 1)
    else if (e.key === 'Escape') {
      if (menuOpen) setMenuOpen(false)
      else toggle(false)
    } else return
    e.preventDefault()
  }

  return (
    <aside
      ref={panel}
      id="why-ppo"
      className="why-panel"
      style={place}
      aria-label="Why PPO?"
      aria-roledescription="carousel"
      onKeyDown={onKey}
    >
      {help}
      <div
        className={`why-head${narrow ? '' : ' draggable'}`}
        {...(narrow ? {} : dragProps)}
        onDoubleClick={() => pressedHandle.current && resetPosition()}
      >
        {!narrow && (
          <button
            type="button"
            className="why-handle"
            aria-label="Move the Why PPO? panel"
            aria-describedby="why-move-help"
            onKeyDown={onMoveKey}
          >
            <svg width="10" height="16" viewBox="0 0 10 16" aria-hidden="true">
              {[2, 8, 14].map((y) => [2, 8].map((x) => <circle key={`${x}${y}`} cx={x} cy={y} r={1.6} />))}
            </svg>
          </button>
        )}
        <h2 ref={heading} tabIndex={-1}>
          Why PPO?
        </h2>
        <div className="why-head-actions">
          {!narrow && (
            <div className="why-menu-wrap">
              <button
                type="button"
                className="why-collapse why-more"
                aria-label="More options"
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen((v) => !v)}
              >
                ⋯
              </button>
              {menuOpen && (
                <div className="why-menu" role="menu">
                  <button type="button" role="menuitem" onClick={resetPosition} disabled={!spot}>
                    Reset position
                  </button>
                </div>
              )}
            </div>
          )}
          <button type="button" className="why-collapse" aria-expanded={true} aria-controls="why-ppo" onClick={() => toggle(false)}>
            Collapse
          </button>
        </div>
      </div>
      <div className="why-slide" aria-live="polite" aria-roledescription="slide" aria-label={`${slide + 1} of ${slides.length}`}>
        <Slide why={why} index={slide} />
      </div>
      <div className="why-nav">
        <button type="button" className="why-step" onClick={() => go(slide - 1)} aria-label="Previous slide">
          ‹
        </button>
        <div className="why-dots" role="group" aria-label="Slides">
          {slides.map((s, i) => (
            <button
              key={s.id}
              type="button"
              className={`why-dot${i === slide ? ' on' : ''}`}
              aria-label={`Slide ${i + 1}: ${s.title}`}
              aria-current={i === slide ? 'step' : undefined}
              onClick={() => go(i)}
            />
          ))}
        </div>
        <button type="button" className="why-step" onClick={() => go(slide + 1)} aria-label="Next slide">
          ›
        </button>
      </div>
    </aside>
  )
}

function Slide({ why, index }: { why: WhyPpo; index: number }) {
  const s = why.slides[index]
  if (s.id === 'bottom') {
    return (
      <>
        <h3>{s.title}</h3>
        <ul className="why-bullets">
          {s.bullets.map((b) => (
            <li key={b}>{b}</li>
          ))}
        </ul>
        <p className="why-foot">{s.footnote}</p>
      </>
    )
  }
  const sources =
    s.id === 'stranded'
      ? [...s.groups.flatMap((g) => [g.ppo.source, g.lqf.source]), ...s.sources]
      : [...s.bars.map((b) => b.source), ...('sources' in s ? s.sources : [])]
  return (
    <>
      <h3>{s.title}</h3>
      <span className="why-unit">{s.unit}</span>
      {s.id === 'throughput' && (
        <Bars rows={s.bars.map((b) => ({ ...b, text: b.ci ? `${b.value} (${b.ci[0]}–${b.ci[1]})` : `${b.value}` }))} />
      )}
      {s.id === 'switching' && (
        <Bars rows={s.bars.map((b) => ({ ...b, text: `${b.value}% · ${b.greenRunS} s green` }))} max={100} />
      )}
      {s.id === 'stranded' && <Grouped groups={s.groups} />}
      <p className="why-sentence">{s.sentence}</p>
      <details className="why-sources">
        <summary>Sources</summary>
        <ul>
          {[...new Set(sources)].map((x) => (
            <li key={x}>{x}</li>
          ))}
        </ul>
      </details>
    </>
  )
}

/** Chart width = the panel's content width (380 px panel), so SVG text renders at its set size. */
const W = 346
/** Room for the monospaced labels: "Fixed time" (78 px) and "533.5 (528.2–538.6)" (148 px) at 13 px. */
const LABEL_W = 88
const TEXT_W = 156

/** Horizontal bars with optional 95% CI whiskers and a direct value label. */
function Bars({ rows, max }: { rows: (WhyBar & { text: string })[]; max?: number }) {
  const top = max ?? Math.max(...rows.map((r) => r.ci?.[1] ?? r.value))
  const plot = W - LABEL_W - TEXT_W
  const x = (v: number) => LABEL_W + (v / top) * plot
  const ROW = 38
  return (
    <svg className="why-chart" viewBox={`0 0 ${W} ${rows.length * ROW + 4}`} role="img" aria-label={rows.map((r) => `${r.label} ${r.text}`).join('; ')}>
      <line x1={LABEL_W} y1={0} x2={LABEL_W} y2={rows.length * ROW} className="why-axis" />
      {rows.map((r, i) => {
        const y = i * ROW + 6
        const end = Math.max(x(r.value), r.ci ? x(r.ci[1]) : 0)
        return (
          <g key={r.key}>
            <title>{r.source}</title>
            <text x={LABEL_W - 8} y={y + 15} textAnchor="end" className="why-label">
              {r.label}
            </text>
            <rect x={LABEL_W} y={y} width={Math.max(1, x(r.value) - LABEL_W)} height={22} rx={3} fill={COLOR[r.key]} />
            {r.ci && <Whisker x1={x(r.ci[0])} x2={x(r.ci[1])} y={y + 11} />}
            <text x={end + 6} y={y + 16} className="why-value">
              {r.text}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

function Whisker({ x1, x2, y }: { x1: number; x2: number; y: number }) {
  return (
    <g className="why-whisker">
      <line x1={x1} y1={y} x2={x2} y2={y} />
      <line x1={x1} y1={y - 5} x2={x1} y2={y + 5} />
      <line x1={x2} y1={y - 5} x2={x2} y2={y + 5} />
    </g>
  )
}

/** Two bars (PPO, LQF) per scenario, labelled directly. */
function Grouped({ groups }: { groups: Extract<WhyPpo['slides'][number], { id: 'stranded' }>['groups'] }) {
  // "video_detrac" in the monospaced label font is 94 px.
  const LW = 104
  const plot = W - LW - 44
  const top = Math.max(...groups.flatMap((g) => [g.ppo.ci[1], g.lqf.ci[1]]))
  const x = (v: number) => LW + (v / top) * plot
  const G = 38
  const bar = (v: number, y: number, key: 'ppo' | 'lqf', source: string): ReactNode => (
    <g>
      <title>{source}</title>
      <rect x={LW} y={y} width={Math.max(1, x(v) - LW)} height={13} rx={2} fill={COLOR[key]} />
      <text x={x(v) + 4} y={y + 11} className="why-value small">
        {Math.round(v)}
      </text>
    </g>
  )
  return (
    <>
      <div className="why-legend" aria-hidden="true">
        <span>
          <i style={{ background: COLOR.ppo }} /> PPO
        </span>
        <span>
          <i style={{ background: COLOR.lqf }} /> LQF
        </span>
        <span title="Fewer vehicles halted and less time lost, with 95% CIs clear of LQF's, and no larger entry queue (halted + waiting to enter)">
          <span>
            <b>Bold</b>: the {groups.filter((g) => g.ppoBetter).length} counted below
          </span>
        </span>
      </div>
      <svg
        className="why-chart"
        viewBox={`0 0 ${W} ${groups.length * G + 4}`}
        role="img"
        aria-label={groups.map((g) => `${g.scenario}: PPO ${Math.round(g.ppo.value)}, LQF ${Math.round(g.lqf.value)}`).join('; ')}
      >
        <line x1={LW} y1={0} x2={LW} y2={groups.length * G} className="why-axis" />
        {groups.map((g, i) => {
          const y = i * G + 3
          return (
            <g key={g.scenario}>
              <text x={LW - 8} y={y + 18} textAnchor="end" className={`why-label${g.ppoBetter ? ' strong' : ''}`}>
                {g.scenario}
              </text>
              {bar(g.ppo.value, y, 'ppo', g.ppo.source)}
              {bar(g.lqf.value, y + 15, 'lqf', g.lqf.source)}
            </g>
          )
        })}
      </svg>
    </>
  )
}
