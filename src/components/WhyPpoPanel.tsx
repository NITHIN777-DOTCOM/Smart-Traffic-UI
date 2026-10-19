import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { useMatch } from 'react-router-dom'
import { useEvidence, useMode } from '../data/hooks'
import { NodeProvider } from '../data/NodeProvider'
import { useNetwork } from '../data/nodes'
import type { WhyBar, WhyPpo } from '../data/types'
import './whyPpo.css'

const OPEN_KEY = 'stc.whyPpo.open'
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
 * pages change. It follows the junction in the URL (or the network's default junction)
 * and shows only when that junction has recorded results to cite.
 */
export function WhyPpoPanel() {
  const { network } = useNetwork()
  const match = useMatch('/node/:id/*')
  const id = match?.params.id ?? network?.defaultNode
  const node = network?.nodes.find((n) => n.id === id && n.status === 'live' && n.dataDir)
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
  // collapsed there, and its pill sits in the page's top margin instead of floating over them.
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

  // On Live Junction the pill is placed just under the header (and scrolls with the page).
  useLayoutEffect(() => {
    const root = document.documentElement
    root.classList.toggle('why-live', onLive)
    const header = document.querySelector<HTMLElement>('.app-header')
    if (!onLive || !header) return
    const ro = new ResizeObserver(() => root.style.setProperty('--why-pill-top', `${header.offsetHeight + 10}px`))
    ro.observe(header)
    return () => {
      ro.disconnect()
      root.classList.remove('why-live')
    }
  }, [onLive])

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

  if (!open) {
    return (
      <button ref={pill} type="button" className="why-pill" aria-expanded={false} aria-controls="why-ppo" onClick={() => toggle(true)}>
        <span className="why-pill-dot" aria-hidden="true" />
        Why PPO?
      </button>
    )
  }

  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.key === 'ArrowRight') go(slide + 1)
    else if (e.key === 'ArrowLeft') go(slide - 1)
    else if (e.key === 'Escape') toggle(false)
    else return
    e.preventDefault()
  }

  return (
    <aside ref={panel} id="why-ppo" className="why-panel" aria-label="Why PPO?" aria-roledescription="carousel" onKeyDown={onKey}>
      <div className="why-head">
        <h2 ref={heading} tabIndex={-1}>
          Why PPO?
        </h2>
        <button type="button" className="why-collapse" aria-expanded={true} aria-controls="why-ppo" onClick={() => toggle(false)}>
          Collapse
        </button>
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

/** Chart width = the panel's content width (300 px panel), so SVG text renders at its set size. */
const W = 266
const LABEL_W = 70
const TEXT_W = 110

/** Horizontal bars with optional 95% CI whiskers and a direct value label. */
function Bars({ rows, max }: { rows: (WhyBar & { text: string })[]; max?: number }) {
  const top = max ?? Math.max(...rows.map((r) => r.ci?.[1] ?? r.value))
  const plot = W - LABEL_W - TEXT_W
  const x = (v: number) => LABEL_W + (v / top) * plot
  const ROW = 30
  return (
    <svg className="why-chart" viewBox={`0 0 ${W} ${rows.length * ROW + 4}`} role="img" aria-label={rows.map((r) => `${r.label} ${r.text}`).join('; ')}>
      <line x1={LABEL_W} y1={0} x2={LABEL_W} y2={rows.length * ROW} className="why-axis" />
      {rows.map((r, i) => {
        const y = i * ROW + 6
        const end = Math.max(x(r.value), r.ci ? x(r.ci[1]) : 0)
        return (
          <g key={r.key}>
            <title>{r.source}</title>
            <text x={LABEL_W - 8} y={y + 12} textAnchor="end" className="why-label">
              {r.label}
            </text>
            <rect x={LABEL_W} y={y} width={Math.max(1, x(r.value) - LABEL_W)} height={18} rx={3} fill={COLOR[r.key]} />
            {r.ci && <Whisker x1={x(r.ci[0])} x2={x(r.ci[1])} y={y + 9} />}
            <text x={end + 6} y={y + 13} className="why-value">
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
  const LW = 84
  const plot = W - LW - 40
  const top = Math.max(...groups.flatMap((g) => [g.ppo.ci[1], g.lqf.ci[1]]))
  const x = (v: number) => LW + (v / top) * plot
  const G = 30
  const bar = (v: number, y: number, key: 'ppo' | 'lqf', source: string): ReactNode => (
    <g>
      <title>{source}</title>
      <rect x={LW} y={y} width={Math.max(1, x(v) - LW)} height={10} rx={2} fill={COLOR[key]} />
      <text x={x(v) + 4} y={y + 9} className="why-value small">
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
              <text x={LW - 8} y={y + 14} textAnchor="end" className={`why-label${g.ppoBetter ? ' strong' : ''}`}>
                {g.scenario}
              </text>
              {bar(g.ppo.value, y, 'ppo', g.ppo.source)}
              {bar(g.lqf.value, y + 12, 'lqf', g.lqf.source)}
            </g>
          )
        })}
      </svg>
    </>
  )
}
