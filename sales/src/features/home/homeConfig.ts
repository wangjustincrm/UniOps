import type { OverviewPeriod, SectionBasis } from './sectionsApi'

// Home's set choices: its periods, the KPI card shape, and the words of the "what is counted" line.

export const PERIODS: { value: OverviewPeriod; label: string; prev: string; prevLong: string }[] = [
  { value: 'this_week', label: 'This week', prev: 'vs LW', prevLong: 'the same days last week' },
  { value: 'last_week', label: 'Last week', prev: 'vs prior wk', prevLong: 'the week before' },
  { value: 'last_4_weeks', label: 'Last 4 weeks', prev: 'vs prior 4 wk', prevLong: 'the 4 weeks before' },
  { value: 'this_month', label: 'This month', prev: 'vs LM', prevLong: 'the same days last month' },
  { value: 'ytd', label: 'Year to date', prev: '', prevLong: '' },
  { value: 'custom', label: 'Custom', prev: 'vs prior', prevLong: 'the same number of days before' },
]

/** One KPI card: its text this period, its number in each period (null: not comparable, e.g. several currencies),
 *  and an optional second line. */
export interface Kpi<M> {
  key: string
  label: string
  text: (m: M) => string
  num: (m: M) => number | null
  note?: (m: M) => string | null
  /** No change badges (e.g. a share: its last year is in the note). */
  noDelta?: boolean
}

// The words for the basis' codes; an unknown code is shown as it is (a new one is seen, never hidden).
const SOURCES: Record<string, string> = { EDI_850: 'EDI purchase orders', SHOPIFY: 'Shopify', AMAZON: 'Amazon', MANUAL: 'Manual' }
const UNITS: Record<string, string> = { ordered: 'ordered', shipped: 'shipped' }
const DAYS: Record<string, string> = { order_date: 'the order date', received: 'the day received' }
const KINDS: Record<string, string> = { PRODUCT: 'Product', MARKETING: 'Marketing', OTHER: 'Other' }
const words = (xs: string[]) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`)
export const sourceName = (s: string) => SOURCES[s] ?? s

/** A section's "what is counted" line, from the basis the server sends with the numbers. */
export function basisText(b: SectionBasis): string {
  const only = Object.entries(b.sale_only_in).map(([s, st]) => `${sourceName(s)} once ${words(st)}`)
  const units = `cans = ${b.unit} ${UNITS[b.units] ?? b.units}${b.net_of_returns ? ', net of returns' : ''}, ${KINDS[b.cans_of_kind] ?? b.cans_of_kind} items only`
  const day = `by ${b.day.map((d) => DAYS[d] ?? d).join(', else ')}`
  const out = b.excluded_statuses.length ? ` · ${words(b.excluded_statuses)} left out` : ''
  return `Counted: ${words(b.sources.map(sourceName))}${only.length ? ` (${only.join('; ')})` : ''} · ${units} · ${day} · ${b.from} – ${b.to}${out}.`
}

/** A name in a table or a line that opens its orders. */
export const LINK = 'h-auto px-0 text-left text-primary-700 underline-offset-2 hover:underline'
