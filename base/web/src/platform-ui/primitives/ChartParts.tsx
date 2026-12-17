import type { ReactNode } from 'react'
import { chartColor } from './chartKit'

// The HTML around an SVG chart: its legend, its tooltip and its table (the same numbers for a screen reader).

export interface ChartSeries {
  key: string
  label: string
}

/** A swatch and a name per series (identity is never colour alone: the tooltip and the table name them too). */
export function ChartLegend({ series }: { series: ChartSeries[] }) {
  if (series.length < 2) return null
  return (
    <ul aria-label="Legend" className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-700">
      {series.map((s, i) => (
        <li key={s.key} className="flex items-center gap-1.5">
          <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: chartColor(i) }} />
          {s.label}
        </li>
      ))}
    </ul>
  )
}

/** The hovered or focused mark's numbers, above the plot at `x` px from the left (kept inside `width`). */
export function ChartTip({ x, width, title, rows, total }: {
  x: number; width: number; title: string; rows: { label: string; value: string; color?: string }[]; total?: string
}) {
  const left = Math.max(0, Math.min(x - 90, width - 180))
  return (
    <div aria-hidden className="pointer-events-none absolute top-0 z-10 w-44 rounded border border-neutral-200 bg-white p-2 text-xs text-neutral-800 shadow"
      style={{ left }}>
      <div className="mb-1 font-semibold">{title}</div>
      {rows.map((r) => (
        <div key={r.label} className="flex items-center justify-between gap-2">
          <span className="flex min-w-0 items-center gap-1">
            {r.color && <span className="inline-block h-2 w-2 shrink-0 rounded-sm" style={{ background: r.color }} />}
            <span className="truncate">{r.label}</span>
          </span>
          <span className="tabular-nums">{r.value}</span>
        </div>
      ))}
      {total !== undefined && <div className="mt-1 flex justify-between border-t border-neutral-100 pt-1 font-medium"><span>Total</span><span className="tabular-nums">{total}</span></div>}
    </div>
  )
}

/** The chart's numbers as a table, read by a screen reader instead of the drawing. */
export function ChartTable({ caption, head, rows }: { caption: string; head: string[]; rows: { key: string; cells: ReactNode[] }[] }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r) => <tr key={r.key}>{r.cells.map((c, i) => (i === 0 ? <th key={i} scope="row">{c}</th> : <td key={i}>{c}</td>))}</tr>)}</tbody>
    </table>
  )
}
