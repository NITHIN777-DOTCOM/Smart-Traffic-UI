import { memo, useId } from 'react'
import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { TooltipProps } from 'recharts'
import type { Bin, UpToNow } from '../data/bins'
import { ARM_LABEL } from '../data/labels'
import { ARMS, formatClock } from '../data/signals'
import type { Arm } from '../data/types'
import { ARM_COLOR, ARM_PATTERN } from './armStyle'
import { AXIS, GRID } from './chartStyle'

interface Props {
  title: string
  sub: string
  yLabel: string
  /** All bins of the clip; bins not yet reached are blanked (null). */
  bins: Bin[]
  visible: number
  /** Mean per arm from 0:00 to the current clip time. */
  upToNow: UpToNow
  /** Fixed for the whole clip so the axis does not jump as bins appear. */
  axis: { max: number; ticks: number[] }
  binS: number
  format: (v: number) => string
}

const MARGIN = { top: 18, right: 20, bottom: 18, left: 4 }

/**
 * SVG patterns for the bars: the arm colour, told apart by fill pattern as well (solid / hatch /
 * dots). In a hidden SVG of their own: Recharts does not render custom children inside a chart.
 */
function ArmPatterns({ prefix }: { prefix: string }) {
  return (
    <svg width="0" height="0" className="visually-hidden" aria-hidden="true" focusable="false">
      <defs>
      {ARMS.map((a) => (
        <pattern
          key={a}
          id={`${prefix}-${a}`}
          width="6"
          height="6"
          patternUnits="userSpaceOnUse"
          patternTransform={ARM_PATTERN[a] === 'hatch' ? 'rotate(45)' : undefined}
        >
          <rect width="6" height="6" fill={ARM_COLOR[a]} fillOpacity={ARM_PATTERN[a] === 'solid' ? 0.85 : 0.55} />
          {ARM_PATTERN[a] === 'hatch' && <rect width="2.6" height="6" fill={ARM_COLOR[a]} />}
          {ARM_PATTERN[a] === 'dots' && <circle cx="3" cy="3" r="1.5" fill="var(--card)" fillOpacity={0.8} />}
        </pattern>
      ))}
      </defs>
    </svg>
  )
}

const fillOf = (prefix: string, a: Arm) => `url(#${prefix}-${a})`

function ArmBinsChartImpl({ title, sub, yLabel, bins, visible, upToNow, axis, binS, format }: Props) {
  const prefix = `pat${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  const now = [{ label: 'Up to now', ...upToNow }]
  const nowText = upToNow.n
    ? `Up to now (0:00–${formatClock(upToNow.until)}): ${ARMS.map((a) => `${ARM_LABEL[a]} ${format(upToNow[a] ?? 0)}`).join(', ')}`
    : 'Up to now: no samples yet'
  return (
    <section className="card chart-card bins-card">
      <div className="chart-head">
        <h2>{title}</h2>
        <span className="muted">{sub}</span>
      </div>
      <ArmPatterns prefix={prefix} />
      <ArmLegend prefix={prefix} />
      <div className="chart-body bins-body">
        <div className="bins-main" role="img" aria-label={`${title}: ${visible} of ${bins.length} ${binS} s bins drawn`}>
          {visible === 0 && <p className="muted chart-empty">The first {binS} s bin appears at {formatClock(binS)}.</p>}
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={bins} margin={MARGIN} barGap={0} barCategoryGap="12%">
              {GRID}
              <XAxis
                dataKey="label"
                {...AXIS}
                interval="preserveStartEnd"
                minTickGap={24}
                label={{ value: 'Clip time (min:s)', position: 'insideBottom', offset: -12, fill: 'var(--muted)', fontSize: 12 }}
              />
              <YAxis
                {...AXIS}
                width={52}
                domain={[0, axis.max]}
                ticks={axis.ticks}
                tickFormatter={(v: number) => format(v)}
                label={{ value: yLabel, angle: -90, position: 'insideLeft', offset: 10, fill: 'var(--muted)', fontSize: 12, style: { textAnchor: 'middle' } }}
              />
              <Tooltip content={<BinTooltip format={format} />} cursor={{ fill: 'var(--divider)', opacity: 0.45 }} />
              {ARMS.map((a) => (
                <Bar
                  key={a}
                  dataKey={a}
                  name={ARM_LABEL[a]}
                  fill={fillOf(prefix, a)}
                  stroke={ARM_COLOR[a]}
                  strokeWidth={0.5}
                  radius={[2, 2, 0, 0]}
                  isAnimationActive={false}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
        {/* "Up to now": the running mean from 0:00, on the same y axis, labelled directly. */}
        <div className="bins-now" role="img" aria-label={nowText}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={now} margin={MARGIN} barGap={3} barCategoryGap="14%">
              {GRID}
              <XAxis dataKey="label" {...AXIS} tick={{ fill: 'var(--text)', fontSize: 12 }} />
              <YAxis hide domain={[0, axis.max]} ticks={axis.ticks} />
              <Tooltip content={<NowTooltip format={format} />} cursor={{ fill: 'var(--divider)', opacity: 0.45 }} />
              {ARMS.map((a) => (
                <Bar
                  key={a}
                  dataKey={a}
                  name={ARM_LABEL[a]}
                  fill={fillOf(prefix, a)}
                  stroke={ARM_COLOR[a]}
                  strokeWidth={0.5}
                  radius={[2, 2, 0, 0]}
                  isAnimationActive={false}
                >
                  <LabelList
                    dataKey={a}
                    position="top"
                    className="bins-now-value"
                    formatter={(v: number | null) => (v === null ? '' : format(v))}
                  />
                </Bar>
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
    </section>
  )
}

/** Re-renders only when the bins, the number drawn or the running mean change, not on every clock tick. */
export const ArmBinsChart = memo(ArmBinsChartImpl)

function ArmLegend({ prefix }: { prefix: string }) {
  return (
    <ul className="arm-legend" aria-label="Arms">
      {ARMS.map((a) => (
        <li key={a}>
          <svg width="14" height="12" viewBox="0 0 14 12" aria-hidden="true">
            <rect x="1" y="1" width="12" height="10" rx="2" fill={fillOf(prefix, a)} stroke={ARM_COLOR[a]} strokeWidth="1" />
          </svg>
          {ARM_LABEL[a]}
        </li>
      ))}
      <li className="muted">bars = mean per bin · right: mean from 0:00 up to now</li>
    </ul>
  )
}

function Rows({ row, format }: { row: Record<Arm, number | null>; format: (v: number) => string }) {
  return ARMS.map((a) => (
    <div key={a} className="chart-tooltip-row">
      <span className="swatch" style={{ background: ARM_COLOR[a] }} />
      <span>{ARM_LABEL[a]}</span>
      <span className="num">{row[a] === null ? '—' : format(row[a])}</span>
    </div>
  ))
}

function BinTooltip({ active, payload, format }: TooltipProps<number, string> & { format: (v: number) => string }) {
  const bin = payload?.[0]?.payload as Bin | undefined
  if (!active || !bin || bin.west === null) return null
  return (
    <div className="chart-tooltip">
      <div className="muted">
        {formatClock(bin.t0)}–{formatClock(bin.t1)} · mean of {bin.n} samples
      </div>
      <Rows row={bin} format={format} />
    </div>
  )
}

function NowTooltip({ active, payload, format }: TooltipProps<number, string> & { format: (v: number) => string }) {
  const now = payload?.[0]?.payload as UpToNow | undefined
  if (!active || !now) return null
  return (
    <div className="chart-tooltip">
      <div className="muted">
        Up to now: 0:00–{formatClock(now.until)} · mean of {now.n} samples
      </div>
      <Rows row={now} format={format} />
    </div>
  )
}
