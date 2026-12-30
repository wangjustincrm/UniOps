import { api } from '@/lib/api'

// Home by section (sales-api GET /reports/sales-sections?section=, app/services/system/overview_sections.py): the
// all-channels strip, Retail and Online, each read on its own.

export type OverviewPeriod = 'this_week' | 'last_week' | 'last_4_weeks' | 'this_month' | 'ytd' | 'custom'
export type Section = 'all' | 'retail' | 'online'
export interface Days { from: string; to: string }

/** A value when the answer holds one currency (else null: read `values`, one per currency, never added together). */
export interface Money { value: string | null; values: Record<string, string> }
/** Sale value, cans (EA of Product items, ordered net of returns) and cases. */
export interface Strip extends Money { cans: number; cases: number }
export interface RetailMeasures extends Strip {
  orders: number
  /** Each line's PO amount for what shipped. */
  shipped_value: string | null
  shipped_values: Record<string, string>
  average_order: string | null
}
export interface OnlineMeasures extends Strip {
  orders: number
  /** Orders with a value above zero (the AOV's orders). */
  paid_orders: number
  aov: string | null
  cans_per_order: number | null
  /** Our own store only (Amazon names no buyer); null elsewhere. */
  customers: number | null
  new_customers: number | null
}
export interface OnlineChannelMeasures extends OnlineMeasures {
  /** Counted but not a sale yet (Amazon: not Shipped). */
  pending_orders: number
  cancelled_orders: number
  cancel_rate: number | null
}
export interface Spans<M> { current: M; previous: M | null; last_year: M }
export interface WeekBy<M> { start: string; end: string; label: string; in_period: boolean; by: Record<string, M> }

/** What a section counts (sales-api `basis`): from the constants its query reads, never written by hand. */
export interface SectionBasis {
  sources: string[]
  /** A source counted only in these statuses (Amazon: Shipped); its other counted orders are Pending. */
  sale_only_in: Record<string, string[]>
  unit: string
  units: string
  net_of_returns: boolean
  /** The item kind counted as cans. */
  cans_of_kind: string
  day: string[]
  from: string
  to: string
  excluded_statuses: string[]
}
interface Head {
  section: Section
  period: OverviewPeriod
  today: string
  current: Days
  previous: Days | null
  last_year: Days
  basis: SectionBasis
  currencies: string[]
}

export interface AllChannels extends Head {
  kpis: Spans<Strip>
  sections: ({ section: 'retail' | 'online' } & Spans<Strip>)[]
  brands: { brand: string | null; current: Strip; last_year: Strip }[]
  /** Orders that are not sales (manual: gifts, extra shipments, internal), by source. */
  not_in_sales: { source: string; orders: number; ea: number }[]
  weeks: WeekBy<Strip>[]
}

export interface RetailDc { node_id: number; name: string; current: RetailMeasures }
export interface RetailChannel {
  /** "node:<account id>" (the customer tree's account) or "partner:<code>" (orders filed nowhere). */
  key: string
  name: string
  current: RetailMeasures
  last_year: RetailMeasures
  share: number | null
  dcs: RetailDc[]
}
export interface RetailProduct {
  item_code: string
  name: string
  brand: string | null
  current: RetailMeasures
  last_year: RetailMeasures
  share: number | null
}
export interface Retail extends Head {
  kpis: Spans<RetailMeasures>
  channels: RetailChannel[]
  products: RetailProduct[]
  weeks: WeekBy<RetailMeasures>[]
}

export interface OnlineChannel extends Spans<OnlineChannelMeasures> { source: string; name: string }
export interface OnlineProduct { item_code: string; name: string; brand: string | null; cans: Record<string, number>; current: OnlineMeasures }
export interface CityRow extends Money { place_id: number; name: string; province: string | null; orders: number; cans: number }
export interface Online extends Head {
  kpis: Spans<OnlineMeasures>
  channels: OnlineChannel[]
  products: OnlineProduct[]
  marketing_items: { item_code: string; name: string; ea: number }[]
  weeks: WeekBy<OnlineMeasures>[]
  /** Our own store (Shopify): orders by paid cans, and the top cities. */
  own_store: {
    sources: string[]
    order_sizes: { label: string; min: number; max: number | null; orders: number }[]
    cities: CityRow[]
  }
}

export interface SectionAnswer { all: AllChannels; retail: Retail; online: Online }

export function fetchSection<S extends Section>(section: S, period: OverviewPeriod, days: Days | null): Promise<SectionAnswer[S]> {
  const p = new URLSearchParams({ section, period, ...(period === 'custom' && days ? days : {}) })
  return api.get<SectionAnswer[S]>(`/reports/sales-sections?${p.toString()}`)
}
