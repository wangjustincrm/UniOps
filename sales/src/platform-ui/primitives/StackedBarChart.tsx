import { useRef } from 'react'
import { ChartLegend, ChartTable, ChartTip, type ChartSeries } from './ChartParts'
import { chartColor, compactNumber, labelEvery, niceScale, showsTick, useMarkFocus } from './chartKit'
import { useElementWidth } from './useResponsive'

export interface BarColumn {
  key: string
  /** The column's full name (tooltip, table, screen reader), e.g. "2026 WK49". */
  label: string
  /** A shorter axis label (default: `label`). */
  tick?: string
  /** Shaded behind: e.g. the columns of the period chosen. */
  highlight?: boolean
  /** Each series' value (a series without one is 0). */
  values: Record<string, number>
}

const M = { top: 8, right: 8, bottom: 22, left: 44 }

/** Bars of stacked series (one colour per series, in the order given), one bar per column, with an axis, a legend, a
 *  tooltip on hover or focus and a table for screen readers. With `onOpen`, a bar is a button (one tab stop: ←/→ move
 *  between bars, Enter opens) and a click on a segment opens that series of the column. Width follows the container. */
export function StackedBarChart({ label, series, columns, format = (n) => n.toLocaleString('en-CA'), axisFormat = compactNumber,
  onOpen, height = 240, emptyText = 'Nothing to show' }: {
  label: string
  series: ChartSeries[]
  columns: BarColumn[]
  format?: (n: number) => string
  axisFormat?: (n: number) => string
  onOpen?: (column: BarColumn, seriesKey?: string) => void
  height?: number
  emptyText?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const width = useElementWidth(box) ?? 600
  const totals = columns.map((c) => series.reduce((t, s) => t + Math.max(0, c.values[s.key] ?? 0), 0))
  const { top, ticks } = niceScale(Math.max(0, ...totals))
  const plotW = Math.max(40, width - M.left - M.right)
  const plotH = height - M.top - M.bottom
  const band = plotW / Math.max(columns.length, 1)
  const barW = Math.max(2, Math.min(28, band * 0.7))
  const every = labelEvery(band)
  const y = (v: number) => M.top + plotH - (v / top) * plotH
  const { active, markProps } = useMarkFocus(columns.length, onOpen ? (i) => onOpen(columns[i]) : undefined)
  const empty = totals.every((t) => t === 0)
  const describe = (c: BarColumn, i: number) =>
    `${c.label}: ${series.filter((s) => c.values[s.key]).map((s) => `${s.label} ${format(c.values[s.key])}`).join(', ') || 'nothing'}; total ${format(totals[i])}`

  return (
    <figure className="m-0 flex min-w-0 flex-col gap-2">
      <div ref={box} className="relative w-full">
        <svg width={width} height={height} role={onOpen ? 'group' : 'img'} aria-label={empty ? `${label}: ${emptyText}` : label}
          className="block max-w-full overflow-visible">
          {ticks.map((t) => (
            <g key={t} aria-hidden>
              <line x1={M.left} x2={M.left + plotW} y1={y(t)} y2={y(t)} stroke="#e5e7eb" />
              <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="#525252" className="tabular-nums">{axisFormat(t)}</text>
            </g>
          ))}
          {columns.map((c, i) => {
            const x = M.left + i * band
            let base = 0
            const showTick = showsTick(i, columns.length, every)
            return (
              <g key={c.key} {...(onOpen ? { ...markProps(i), role: 'button', 'aria-label': describe(c, i) } : { onMouseEnter: markProps(i).onMouseEnter, onMouseLeave: markProps(i).onMouseLeave })}
                onClick={onOpen ? () => onOpen(c) : undefined} className={onOpen ? 'cursor-pointer outline-none' : undefined}>
                <rect x={x} y={M.top} width={band} height={plotH} fill={c.highlight ? '#f1f5f9' : 'transparent'} />
                {active === i && <rect x={x} y={M.top} width={band} height={plotH} fill="none" stroke="#94a3b8" strokeDasharray="3 2" />}
                {series.map((s, si) => {
                  const v = Math.max(0, c.values[s.key] ?? 0)
                  if (!v) return null
                  const y0 = y(base + v)
                  const h = Math.max(1, y(base) - y0 - (base > 0 ? 1 : 0))
                  base += v
                  return <rect key={s.key} x={x + (band - barW) / 2} y={y0} width={barW} height={h} fill={chartColor(si)} rx={1}
                    onClick={onOpen ? (e) => { e.stopPropagation(); onOpen(c, s.key) } : undefined} data-series={s.key} />
                })}
                {showTick && (
                  <text x={x + band / 2} y={height - 6} textAnchor="middle" fontSize={11} fill="#525252" aria-hidden>{c.tick ?? c.label}</text>
                )}
              </g>
            )
          })}
        </svg>
        {active !== null && columns[active] && (
          <ChartTip x={M.left + (active + 0.5) * band} width={width} title={columns[active].label} total={format(totals[active])}
            rows={series.map((s, si) => ({ s, si })).filter(({ s }) => columns[active].values[s.key])
              .map(({ s, si }) => ({ label: s.label, value: format(columns[active].values[s.key]), color: chartColor(si) }))} />
        )}
      </div>
      <ChartLegend series={series} />
      <ChartTable caption={label} head={['', ...series.map((s) => s.label), 'Total']}
        rows={columns.map((c, i) => ({ key: c.key, cells: [c.label, ...series.map((s) => format(c.values[s.key] ?? 0)), format(totals[i])] }))} />
    </figure>
  )
}
