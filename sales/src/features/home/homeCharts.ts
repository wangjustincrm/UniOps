import type { BarColumn, ChartSeries, LinePoint, LineSeries } from '@/platform-ui'
import type { Money, WeekBy } from './sectionsApi'

// The series and columns of Home's charts, from a section's weeks.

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

/** Weekly bars, one per week, stacked by the weeks' keys (sections, retailers) in the order given. */
export function weeklyBars<M extends Money & { cases: number }>(weeks: WeekBy<M>[], order: ChartSeries[], measure: Measure,
): { series: ChartSeries[]; columns: BarColumn[] } {
  const { series, keep } = fold(order)
  const columns = weeks.map((w) => {
    const values: Record<string, number> = {}
    for (const [k, m] of Object.entries(w.by)) {
      const key = keep.has(k) ? k : OTHER
      values[key] = (values[key] ?? 0) + (measure === 'value' ? Number(m.value ?? 0) : m.cases)
    }
    return { key: w.start, label: weekLabel(w), tick: weekTick(w), highlight: w.in_period, values }
  })
  return { series, columns }
}

/** Weekly lines, one per key (online channels): the points and a series each. */
export function weeklyLines<M extends Money>(weeks: WeekBy<M>[], order: ChartSeries[]): { points: LinePoint[]; lines: LineSeries[] } {
  const points = weeks.map((w) => ({ key: w.start, label: weekLabel(w), tick: weekTick(w), highlight: w.in_period }))
  const lines = order.map((s) => ({ ...s, values: weeks.map((w) => (w.by[s.key]?.value == null ? (w.by[s.key] ? null : 0) : Number(w.by[s.key].value))) }))
  return { points, lines }
}

/** The order sizes as bars (one series). */
export function sizeBars(sizes: { label: string; orders: number }[]): { series: ChartSeries[]; columns: BarColumn[] } {
  return {
    series: [{ key: 'orders', label: 'Orders' }],
    columns: sizes.map((s) => ({ key: s.label, label: s.label === 'Free only' ? 'Free items only' : `${s.label} cans`, tick: s.label, values: { orders: s.orders } })),
  }
}
