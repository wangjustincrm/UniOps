import { api } from '@/lib/api'

// The Sales overview of Home (sales-api GET /reports/sales-overview, app/services/system/sales_overview.py).

export type OverviewPeriod = 'this_week' | 'last_week' | 'last_4_weeks' | 'this_month' | 'ytd' | 'custom'
export interface Days { from: string; to: string }

export interface Measures {
  orders: number
  /** EA ordered net of returns. */
  ea: number
  cases: number
  /** The goods value when the answer holds one currency; null when several (then read `values`). */
  value: string | null
  values: Record<string, string>
}
export interface OnlineMeasures extends Measures {
  aov: string | null
  ea_per_order: number | null
  customers: number
  new_customers: number
}
export interface Kpis { sell_in: Measures; online: OnlineMeasures }
export interface ChannelRow {
  key: string
  name: string
  /** The customer tree's account the orders are filed under; null: the partner (orders filed nowhere). */
  node_id: number | null
  partner_code: string | null
  current: Measures
  last_year: Measures
  share: number | null
}
export interface ProductRow { item_code: string | null; name: string; current: Measures; last_year: Measures; share: number | null }
export interface WeekRow {
  start: string
  end: string
  label: string
  in_period: boolean
  channels: Record<string, Measures>
  online: OnlineMeasures & { items: Record<string, number> }
}
export interface OnlineProduct extends OnlineMeasures { item_code: string | null; name: string; share: number | null }
export interface CityRow extends Measures { place_id: number; name: string; province: string | null }
/** What a section's numbers are (sales-api `basis`): from the constants and filters its query reads, never written by hand. */
export interface Basis {
  /** The order sources counted; null: every one (all channels). */
  sources: string[] | null
  /** The channels holding the section's orders in the period, the first few by value; and how many more. */
  channels: string[]
  more_channels: number
  unit: string
  /** Which EA: "ordered" or "shipped". */
  units: string
  net_of_returns: boolean
  /** The day an order counts on: the first of these it has ("order_date", "received"). */
  day: string[]
  from: string
  to: string
  excluded_statuses: string[]
}
export interface Overview {
  period: OverviewPeriod
  today: string
  current: Days
  previous: Days | null
  last_year: Days
  currencies: string[]
  /** The Order statuses never counted (Draft, Cancelled): the Orders list's filter for the same orders. */
  excluded_statuses: string[]
  basis: { sell_in: Basis; online: Basis }
  kpis: { current: Kpis; previous: Kpis | null; last_year: Kpis }
  /** Every channel of the weeks read, in a fixed order (the chart's colours follow it). */
  channel_order: Pick<ChannelRow, 'key' | 'name' | 'node_id' | 'partner_code'>[]
  channels: ChannelRow[]
  products: ProductRow[]
  weeks: WeekRow[]
  online: {
    products: OnlineProduct[]
    order_sizes: { label: string; min: number; max: number | null; orders: number }[]
    cities: CityRow[]
  }
}

export function fetchOverview(period: OverviewPeriod, days: Days | null): Promise<Overview> {
  const p = new URLSearchParams({ period, ...(period === 'custom' && days ? days : {}) })
  return api.get<Overview>(`/reports/sales-overview?${p.toString()}`)
}
