import { useCallback } from 'react'
import { formatMoney, formatNumber, useOpenView, type Filter } from '@/platform-ui'
import type { ChannelRow, Days, Measures, Overview } from './overviewApi'

// From Home into the Orders list: the same orders the overview counts — ordered on those days (the order date),
// neither Draft nor Cancelled — narrowed to a channel, a product, the online store or a city.

export const ONLINE_SOURCE = 'SHOPIFY'

const daysText = (d: Days) => (d.from === d.to ? d.from : `${d.from} – ${d.to}`)

export function orderFilters(o: Pick<Overview, 'excluded_statuses'>, days: Days, ...more: Filter[]): Filter[] {
  return [
    { field: 'order_date', op: 'between', value: [days.from, days.to], label: `Ordered ${daysText(days)}` },
    { field: 'order_status', op: 'not_in', value: o.excluded_statuses, label: `Status not ${o.excluded_statuses.join(' or ')}` },
    ...more,
  ]
}

export const channelFilter = (c: Pick<ChannelRow, 'node_id' | 'partner_code' | 'name'>): Filter =>
  c.node_id != null
    ? { field: 'customer_group', op: 'under', value: [String(c.node_id)], label: `Customer group under ${c.name}` }
    : { field: 'partner_code', op: 'eq', value: c.partner_code ?? '', label: `Partner ${c.name}` }
export const itemFilter = (code: string, name: string): Filter => ({ field: 'item_code', op: 'eq', value: code, label: `Item ${name}` })
export const onlineFilter: Filter = { field: 'source_type', op: 'eq', value: ONLINE_SOURCE, label: 'Online store' }
export const placeFilter = (id: number, name: string): Filter => ({ field: 'place', op: 'under', value: [String(id)], label: `Place under ${name}` })

/** Opens the Orders list with the overview's filters, under a name that says what it is. */
export function useOpenOrders(o: Overview | undefined) {
  const openView = useOpenView()
  return useCallback((name: string, days: Days, ...more: Filter[]) => {
    if (!o) return
    openView('/orders', 'orders', { name: `${name} · ${daysText(days)}`, state: { filters: orderFilters(o, days, ...more) } })
  }, [o, openView])
}

/** A value as text: one amount, or each currency's (never added together). */
export const moneyText = (m: Pick<Measures, 'value' | 'values'>) =>
  m.value != null ? formatMoney(m.value) : Object.entries(m.values).map(([c, v]) => formatMoney(v, c)).join(' · ')
/** A value as a number for a chart or a delta; null when the answer holds several currencies. */
export const moneyNumber = (m: Pick<Measures, 'value'> | null | undefined) => (m?.value != null ? Number(m.value) : null)
export const pct = (s: number | null | undefined) => (s == null ? '—' : `${(s * 100).toFixed(1)}%`)
export const count = (n: number) => formatNumber(n)
