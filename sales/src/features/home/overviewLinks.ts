import { useCallback } from 'react'
import { formatMoney, formatNumber, useOpenView, type Filter } from '@/platform-ui'
import type { Days, Money, SectionBasis } from './sectionsApi'

// From Home into the Orders list: the same orders a section counts — ordered on those days (the order date), not in
// the excluded statuses — narrowed with the Orders list's own filters (source, customer group, item, place, status).

const daysText = (d: Days) => (d.from === d.to ? d.from : `${d.from} – ${d.to}`)

export function orderFilters(b: Pick<SectionBasis, 'excluded_statuses'>, days: Days, ...more: Filter[]): Filter[] {
  return [
    { field: 'order_date', op: 'between', value: [days.from, days.to], label: `Ordered ${daysText(days)}` },
    { field: 'order_status', op: 'not_in', value: b.excluded_statuses, label: `Status not ${b.excluded_statuses.join(' or ')}` },
    ...more,
  ]
}

export const sourceFilter = (sources: string[], label: string): Filter =>
  sources.length === 1
    ? { field: 'source_type', op: 'eq', value: sources[0], label }
    : { field: 'source_type', op: 'in', value: sources, label }
/** A retail channel's key: "node:<id>" (a customer group) or "partner:<code>" (orders filed nowhere). */
export const channelFilter = (key: string, name: string): Filter => {
  const [kind, id] = [key.slice(0, key.indexOf(':')), key.slice(key.indexOf(':') + 1)]
  return kind === 'node'
    ? { field: 'customer_group', op: 'under', value: [id], label: `Customer group under ${name}` }
    : { field: 'partner_code', op: 'eq', value: id, label: `Partner ${name}` }
}
export const groupFilter = (nodeId: number, name: string): Filter => ({ field: 'customer_group', op: 'under', value: [String(nodeId)], label: `Customer group under ${name}` })
export const itemFilter = (code: string, name: string): Filter => ({ field: 'item_code', op: 'eq', value: code, label: `Item ${name}` })
export const placeFilter = (id: number, name: string): Filter => ({ field: 'place', op: 'under', value: [String(id)], label: `Place under ${name}` })
/** A source counted only in some statuses (Amazon: Shipped): its sales, or its Pending orders (counted, not yet in them). */
export const saleStatusFilter = (statuses: string[]): Filter => ({ field: 'fulfillment_status', op: 'in', value: statuses, label: `Fulfillment ${statuses.join(' or ')}` })
export const pendingFilter = (statuses: string[]): Filter => ({ field: 'fulfillment_status', op: 'not_in', value: statuses, label: `Fulfillment not ${statuses.join(' or ')}` })

/** Opens the Orders list with a section's filters, under a name that says what it is. */
export function useOpenOrders(b: Pick<SectionBasis, 'excluded_statuses'> | undefined) {
  const openView = useOpenView()
  return useCallback((name: string, days: Days, ...more: Filter[]) => {
    if (!b) return
    openView('/orders', 'orders', { name: `${name} · ${daysText(days)}`, state: { filters: orderFilters(b, days, ...more) } })
  }, [b, openView])
}

const dollars = (amount: string | number, cents: boolean, currency?: string) => {
  const n = Number(amount)
  const text = cents ? formatMoney(Math.abs(n)) : formatNumber(Math.round(Math.abs(n)))
  return `${n < 0 ? '-' : ''}$${text}${currency ? ` ${currency}` : ''}`
}
/** A value as text in whole dollars ($9,688,429): one amount, or each currency's with its code (never added together). */
export const moneyText = (m: Money) =>
  m.value != null ? dollars(m.value, false) : Object.entries(m.values).map(([c, v]) => dollars(v, false, c)).join(' · ')
/** An amount with its cents ($71.19), e.g. an AOV; '—' when there is none. */
export const centsText = (amount: string | null | undefined) => (amount == null ? '—' : dollars(amount, true))
/** An amount in whole dollars; '—' when there is none. */
export const dollarsText = (amount: string | null | undefined) => (amount == null ? '—' : dollars(amount, false))
/** A value as a number for a chart or a delta; null when the answer holds several currencies. */
export const moneyNumber = (m: Pick<Money, 'value'> | null | undefined) => (m?.value != null ? Number(m.value) : null)
export const pct = (s: number | null | undefined) => (s == null ? '—' : `${(s * 100).toFixed(1)}%`)
export const count = (n: number | null | undefined) => (n == null ? '—' : formatNumber(n))
export const whole = (n: number) => formatNumber(Math.round(n))
