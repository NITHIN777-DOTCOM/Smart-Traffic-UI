import { useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useEvidence } from '../data/hooks'
import type { Ci, RefColumn, ScenarioReference as Ref } from '../data/types'

const KEY = 'stc.scenarioRef'

function load(fallback: string): string {
  try {
    return localStorage.getItem(KEY) ?? fallback
  } catch {
    return fallback
  }
}

function save(s: string): void {
  try {
    localStorage.setItem(KEY, s)
  } catch {
    // not remembered; the choice still applies on this page
  }
}

/** Round half up, so 18.95 shows as 19.0 like the paper (18.95 is 18.9499... in binary). */
const round = (v: number, dp: number) => (Math.round(v * 10 ** dp + 1e-9) / 10 ** dp).toFixed(dp)

/** Small values keep two decimals (0.00 vs 0.01 is a real difference); counts are whole. */
function fmt(c: RefColumn, v: Ci): string {
  if (c === 'stranded' || c === 'strandedLossS') return round(v.mean, 0)
  return v.mean < 1 ? round(v.mean, 2) : round(v.mean, 1)
}

const ci = (v: Ci) => (v.lo !== null && v.hi !== null ? `95% CI ${v.lo}–${v.hi}` : '')

/** "SUMO results · <scenario>": the paper's Table 8 values for the chosen scenario. */
export function ScenarioReference() {
  const { data: ev } = useEvidence()
  const ref = ev?.simulation?.scenarioReference
  if (!ref) return null
  return <Card refData={ref} />
}

function Card({ refData }: { refData: Ref }) {
  const ids = refData.scenarios.map((s) => s.scenario)
  const [picked, setPicked] = useState(() => {
    const s = load(refData.default)
    return ids.includes(s) ? s : refData.default
  })
  const buttons = useRef<Record<string, HTMLButtonElement | null>>({})
  const sc = refData.scenarios.find((s) => s.scenario === picked) ?? refData.scenarios[0]
  const pick = (s: string) => {
    setPicked(s)
    save(s)
  }
  const onKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0
    if (!step) return
    e.preventDefault()
    const next = ids[(i + step + ids.length) % ids.length]
    buttons.current[next]?.focus()
    pick(next)
  }
  const cols = refData.columns.filter((c) => c.key !== 'strandedLossS')
  const bold = (col: RefColumn, row: string) => sc.best[col] === row

  return (
    <section className="card scenario-ref" aria-labelledby="scenario-ref-h">
      <div className="scenario-ref-head">
        <h2 id="scenario-ref-h">SUMO results · {sc.label}</h2>
        <div role="radiogroup" aria-label="Scenario" className="scenario-tabs">
          {refData.scenarios.map((s, i) => (
            <button
              key={s.scenario}
              ref={(el) => {
                buttons.current[s.scenario] = el
              }}
              type="button"
              role="radio"
              aria-checked={s.scenario === sc.scenario}
              tabIndex={s.scenario === sc.scenario ? 0 : -1}
              className={s.scenario === sc.scenario ? 'on' : ''}
              onClick={() => pick(s.scenario)}
              onKeyDown={(e) => onKey(e, i)}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>
      <div className="table-scroll">
        <table title={`${refData.rule} Source: ${refData.source}`}>
          <thead>
            <tr>
              <th scope="col">Controller</th>
              {cols.map((c) => (
                <th key={c.key} scope="col" className="num-col">
                  {c.key === 'stranded' ? 'Stranded (loss)' : c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sc.rows.map((r) => (
              <tr key={r.key} title={r.source}>
                <th scope="row">{r.label}</th>
                {cols.map((c) =>
                  c.key === 'stranded' ? (
                    <td key={c.key} className="num" title={`${ci(r.values.stranded)}; loss ${ci(r.values.strandedLossS)}`}>
                      <Val on={bold('stranded', r.key)} text={fmt('stranded', r.values.stranded)} /> (
                      <Val on={bold('strandedLossS', r.key)} text={fmt('strandedLossS', r.values.strandedLossS)} />)
                    </td>
                  ) : (
                    <td key={c.key} className="num" title={ci(r.values[c.key])}>
                      <Val on={bold(c.key, r.key)} text={fmt(c.key, r.values[c.key])} />
                    </td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Val({ on, text }: { on: boolean; text: string }) {
  return on ? <strong>{text}</strong> : <span className="ref-plain">{text}</span>
}
