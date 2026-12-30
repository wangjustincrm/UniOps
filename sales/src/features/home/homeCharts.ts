import type { BarColumn, ChartSeries, LinePoint, LineSeries } from '@/platform-ui'
import type { Overview } from './overviewApi'

// The series and columns of Home's charts, from the overview.

export type Measure = 'value' | 'cases'
const MAX_SERIES = 8  // the chart's colours; more fold into "Other"
export const OTHER = 'other'

/** The series in a fixed order, the eighth and after folded into "Other". */
function fold(all: ChartSeries[]): { series: ChartSeries[]; keep: Set<string> } {
  const kept = all.slice(0, all.length > MAX_SERIES ? MAX_SERIES - 1 : MAX_SERIES)
  return { series: kept.length < all.length ? [...kept, { key: OTHER, label: 'Other' }] : kept, keep: new Set(kept.map((s) => s.key)) }
}

const weekLabel = (w: { label: string; start: string }) => `${w.label} (week of ${w.start})`
const weekTick = (w: { label: string }) => w.label.slice(5)  // "WK49"

/** The weekly sell-in bars: one per week, stacked by channel. */
export function weeklyBars(o: Overview, measure: Measure): { series: ChartSeries[]; columns: BarColumn[] } {
  const { series, keep } = fold(o.channel_order.map((c) => ({ key: c.key, label: c.name })))
  const columns = o.weeks.map((w) => {
    const values: Record<string, number> = {}
    for (const [k, m] of Object.entries(w.channels)) {
      const key = keep.has(k) ? k : OTHER
      values[key] = (values[key] ?? 0) + (measure === 'value' ? Number(m.value ?? 0) : m.cases)
    }
    return { key: w.start, label: weekLabel(w), tick: weekTick(w), highlight: w.in_period, values }
  })
  return { series, columns }
}

/** The online store's weeks: the points, its sales (one line) and its units by product (a line each). */
export function onlineLines(o: Overview): { points: LinePoint[]; sales: LineSeries[]; units: LineSeries[] } {
  const points = o.weeks.map((w) => ({ key: w.start, label: weekLabel(w), tick: weekTick(w), highlight: w.in_period }))
  const sales = [{ key: 'sales', label: 'Online sales', values: o.weeks.map((w) => (w.online.value == null ? null : Number(w.online.value))) }]
  const totals = new Map<string, number>()
  for (const w of o.weeks) for (const [k, n] of Object.entries(w.online.items)) totals.set(k, (totals.get(k) ?? 0) + n)
  const names = new Map(o.online.products.map((p) => [p.item_code ?? '', p.name]))
  const ranked = [...totals.entries()].filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  const { series, keep } = fold(ranked.map(([k]) => ({ key: k, label: names.get(k) ?? (k || 'No item') })))
  const units = series.map((s) => ({
    ...s,
    values: o.weeks.map((w) => Object.entries(w.online.items)
      .filter(([k]) => (s.key === OTHER ? !keep.has(k) : k === s.key)).reduce((t, [, n]) => t + n, 0)),
  }))
  return { points, sales, units }
}

/** The order sizes as bars (one series). */
export function sizeBars(o: Overview): { series: ChartSeries[]; columns: BarColumn[] } {
  return {
    series: [{ key: 'orders', label: 'Orders' }],
    columns: o.online.order_sizes.map((s) => ({ key: s.label, label: s.label === 'Free only' ? 'Free items only' : `${s.label} cans`, tick: s.label, values: { orders: s.orders } })),
  }
}
