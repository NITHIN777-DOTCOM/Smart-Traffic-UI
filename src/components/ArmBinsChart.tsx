import { memo } from 'react'
import { Bar, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { TooltipProps } from 'recharts'
import type { Bin } from '../data/bins'
import { ARM_LABEL } from '../data/labels'
import { ARMS, formatClock } from '../data/signals'
import { ARM_COLOR, ARM_DASH } from './armStyle'
import { AXIS, GRID } from './chartStyle'

interface Props {
  title: string
  sub: string
  yLabel: string
  /** All bins of the clip; bins not yet reached are blanked (null). */
  bins: Bin[]
  visible: number
  /** Fixed for the whole clip so the axis does not jump as bins appear. */
  axis: { max: number; ticks: number[] }
  binS: number
  format: (v: number) => string
}

function ArmBinsChartImpl({ title, sub, yLabel, bins, visible, axis, binS, format }: Props) {
  return (
    <section className="card chart-card bins-card">
      <div className="chart-head">
        <h2>{title}</h2>
        <span className="muted">{sub}</span>
      </div>
      <ArmLegend />
      <div className="chart-body" role="img" aria-label={`${title}: ${visible} of ${bins.length} ${binS} s bins drawn`}>
        {visible === 0 && <p className="muted chart-empty">The first {binS} s bin appears at {formatClock(binS)}.</p>}
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={bins} margin={{ top: 8, right: 12, bottom: 18, left: 4 }} barGap={0} barCategoryGap="12%">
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
                key={`bar-${a}`}
                dataKey={a}
                name={ARM_LABEL[a]}
                fill={ARM_COLOR[a]}
                fillOpacity={0.8}
                radius={[2, 2, 0, 0]}
                isAnimationActive={false}
              />
            ))}
            {ARMS.map((a) => (
              <Line
                key={`line-${a}`}
                dataKey={a}
                name={`${ARM_LABEL[a]} trend`}
                stroke={ARM_COLOR[a]}
                strokeWidth={2}
                strokeDasharray={ARM_DASH[a]}
                dot={false}
                activeDot={{ r: 4, stroke: 'var(--card)', strokeWidth: 2 }}
                connectNulls={false}
                legendType="none"
                isAnimationActive={false}
              />
            ))}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </section>
  )
}

/** Re-renders only when the bins or the number drawn change, not on every clock tick. */
export const ArmBinsChart = memo(ArmBinsChartImpl)

export function ArmLegend() {
  return (
    <ul className="arm-legend" aria-label="Arms">
      {ARMS.map((a) => (
        <li key={a}>
          <svg width="34" height="12" viewBox="0 0 34 12" aria-hidden="true">
            <rect x="0" y="2" width="10" height="10" rx="2" fill={ARM_COLOR[a]} fillOpacity={0.8} />
            <line x1="14" y1="6" x2="34" y2="6" stroke={ARM_COLOR[a]} strokeWidth="2" strokeDasharray={ARM_DASH[a]} />
          </svg>
          {ARM_LABEL[a]}
        </li>
      ))}
      <li className="muted">bars = bin mean · line = trend</li>
    </ul>
  )
}

function BinTooltip({ active, payload, format }: TooltipProps<number, string> & { format: (v: number) => string }) {
  const bin = payload?.[0]?.payload as Bin | undefined
  if (!active || !bin || bin.west === null) return null
  return (
    <div className="chart-tooltip">
      <div className="muted">
        {formatClock(bin.t0)}–{formatClock(bin.t1)} · mean of {bin.n} samples
      </div>
      {ARMS.map((a) => (
        <div key={a} className="chart-tooltip-row">
          <span className="swatch" style={{ background: ARM_COLOR[a] }} />
          <span>{ARM_LABEL[a]}</span>
          <span className="num">{bin[a] === null ? '—' : format(bin[a])}</span>
        </div>
      ))}
    </div>
  )
}
