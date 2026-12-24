import { useRef } from 'react'
import { ChartLegend, ChartTable, ChartTip, type ChartSeries } from './ChartParts'
import { chartColor, compactNumber, labelEvery, niceScale, showsTick, useMarkFocus } from './chartKit'
import { useElementWidth } from './useResponsive'

export interface LinePoint {
  key: string
  /** The point's full name (tooltip, table, screen reader). */
  label: string
  /** A shorter axis label (default: `label`). */
  tick?: string
  /** Shaded behind: e.g. the points of the period chosen. */
  highlight?: boolean
}
export interface LineSeries extends ChartSeries {
  /** One value per point (null: none there, the line breaks). */
  values: (number | null)[]
}

const M = { top: 8, right: 8, bottom: 22, left: 44 }

/** Lines over the same points (one colour per series, in the order given; one axis), with a legend, a crosshair and
 *  tooltip on hover or focus and a table for screen readers. With `onOpen`, each point is a button (one tab stop: ←/→
 *  move, Enter opens). Width follows the container. */
export function LineChart({ label, points, series, format = (n) => n.toLocaleString('en-CA'), axisFormat = compactNumber,
  onOpen, height = 200 }: {
  label: string
  points: LinePoint[]
  series: LineSeries[]
  format?: (n: number) => string
  axisFormat?: (n: number) => string
  onOpen?: (point: LinePoint, index: number) => void
  height?: number
}) {
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box) ?? 600
  const { top, ticks } = niceScale(Math.max(0, ...series.flatMap((s) => s.values.map((v) => v ?? 0))))
  const plotW = Math.max(40, width - M.left - M.right)
  const plotH = height - M.top - M.bottom
  const band = plotW / Math.max(points.length, 1)
  const every = labelEvery(band)
  const x = (i: number) => M.left + (i + 0.5) * band
  const y = (v: number) => M.top + plotH - (Math.max(0, v) / top) * plotH
  const { active, markProps } = useMarkFocus(points.length, onOpen ? (i) => onOpen(points[i], i) : undefined)
  const path = (values: (number | null)[]) => values.map((v, i) => (v == null ? '' : `${i === 0 || values[i - 1] == null ? 'M' : 'L'}${x(i)},${y(v)}`)).join('')
  const describe = (i: number) => `${points[i].label}: ${series.map((s) => `${s.label} ${s.values[i] == null ? 'none' : format(s.values[i]!)}`).join(', ')}`

  return (
    <figure className="m-0 flex min-w-0 flex-col gap-2">
      <div ref={box} className="relative w-full">
        <svg width={width} height={height} role={onOpen ? 'group' : 'img'} aria-label={label} className="block max-w-full overflow-visible">
          {ticks.map((t) => (
            <g key={t} aria-hidden>
              <line x1={M.left} x2={M.left + plotW} y1={y(t)} y2={y(t)} stroke="#e5e7eb" />
              <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="#525252" className="tabular-nums">{axisFormat(t)}</text>
            </g>
          ))}
          {points.map((p, i) => p.highlight && <rect key={`h${p.key}`} x={M.left + i * band} y={M.top} width={band} height={plotH} fill="#f1f5f9" aria-hidden />)}
          {series.map((s, si) => <path key={s.key} d={path(s.values)} fill="none" stroke={chartColor(si)} strokeWidth={2} strokeLinejoin="round" aria-hidden />)}
          {active !== null && (
            <g aria-hidden>
              <line x1={x(active)} x2={x(active)} y1={M.top} y2={M.top + plotH} stroke="#94a3b8" strokeDasharray="3 2" />
              {series.map((s, si) => s.values[active] != null && (
                <circle key={s.key} cx={x(active)} cy={y(s.values[active]!)} r={4} fill={chartColor(si)} stroke="#fff" strokeWidth={2} />
              ))}
            </g>
          )}
          {points.map((p, i) => (
            <g key={p.key} {...(onOpen ? { ...markProps(i), role: 'button', 'aria-label': describe(i) } : { onMouseEnter: markProps(i).onMouseEnter, onMouseLeave: markProps(i).onMouseLeave })}
              onClick={onOpen ? () => onOpen(p, i) : undefined} className={onOpen ? 'cursor-pointer outline-none' : undefined}>
              <rect x={M.left + i * band} y={M.top} width={band} height={plotH} fill="transparent" />
              {showsTick(i, points.length, every) && (
                <text x={x(i)} y={height - 6} textAnchor="middle" fontSize={11} fill="#525252" aria-hidden>{p.tick ?? p.label}</text>
              )}
            </g>
          ))}
        </svg>
        {active !== null && points[active] && (
          <ChartTip x={x(active)} width={width} title={points[active].label}
            rows={series.map((s, si) => ({ label: s.label, value: s.values[active] == null ? '—' : format(s.values[active]!), color: chartColor(si) }))} />
        )}
      </div>
      <ChartLegend series={series} />
      <ChartTable caption={label} head={['', ...series.map((s) => s.label)]}
        rows={points.map((p, i) => ({ key: p.key, cells: [p.label, ...series.map((s) => (s.values[i] == null ? '—' : format(s.values[i]!)))] }))} />
    </figure>
  )
}
