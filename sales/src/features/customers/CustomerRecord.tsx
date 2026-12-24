import { useContext, useState } from 'react'
import {
  AddressView, DetailList, EmptyState, PathCell, RecordHistory, RecordSheet, RecordSheetHostContext, SensitiveValue, Stack, Text, compareRecord,
  formatDate, formatDateTime, formatMoney, queryKeys, useListCount, useRecord, useRefresh, type ListScope, type RecordFact, type RecordTab,
} from '@/platform-ui'
import { OrderList } from '@/features/orders/OrdersPage'
import { ordersClient } from '@/features/orders/ordersApi'
import { customersClient, fetchCustomer, type CustomerAddress, type CustomerRead } from './customersApi'

function Addresses({ items }: { items: CustomerAddress[] }) {
  if (!items.length) return <EmptyState title="No address on their orders" className="p-6" />
  return (
    <Stack gap={3}>
      <Text tone="soft" size="xs">Where their orders went, the latest first (read from the orders: never kept on the customer).</Text>
      {items.map((a, i) => (
        <Stack key={i} gap={1} className="rounded border border-neutral-200 p-3">
          <AddressView value={a.address} />
          <Text tone="soft" size="xs">{a.orders} {a.orders === 1 ? 'order' : 'orders'} · last {formatDate(a.last_used)}</Text>
        </Stack>
      ))}
    </Stack>
  )
}

/** A customer's record (user 2026-12-01) — in the Customers list's sheet and in its own tab (/customers/:id) alike:
 *  who they are, what their orders say (how many, net spent, where they last ordered to), their Orders (the list
 *  itself, scoped to them: the server's lock), the addresses their orders went to, and History. Personal data: only
 *  for whom holds sales.customer.read (the server's). */
export function CustomerRecord({ row }: { row: CustomerRead }) {
  const host = useContext(RecordSheetHostContext)
  const q = useRecord(customersClient, row.id, fetchCustomer, { errors: 'inline' })
  const refresh = useRefresh(q, { queryKey: queryKeys.detail(customersClient, row.id), compare: compareRecord, noChange: 'Up to date', auto: 'follow' })
  const c = q.data ?? row
  const scope: ListScope = { kind: 'customer', label: `Customer = ${c.name ?? c.email}`, filters: [{ field: 'customer_id', op: 'eq', value: String(c.id) }] }
  const orders = useListCount(ordersClient, { page: 1, pageSize: 1, scope: scope.filters })
  const [ownTab, setOwnTab] = useState<string | undefined>(undefined)
  const facts: RecordFact[] = [
    { label: 'Orders', value: c.order_count },
    { label: 'Net spent', value: c.net_spent != null ? formatMoney(c.net_spent, c.currency ?? 'CAD') : c.mixed_currency ? 'Mixed currencies' : '—',
      hint: c.mixed_currency ? 'not added across currencies' : 'after refunds, Draft and Cancelled left out' },
    { label: 'Last order', value: c.last_order_at ? formatDate(c.last_order_at) : '—',
      hint: c.first_order_at ? `first ${formatDate(c.first_order_at)}` : undefined },
    { label: 'Last place', value: <PathCell value={c.last_place} max={3} /> },
  ]
  const tabs: RecordTab[] = [
    { id: 'overview', label: 'Overview', render: () => (
      <DetailList items={[
        ['Name', c.name ?? '—'], ['Email', <SensitiveValue source={customersClient} id={c.id} path="email" label="email" value={c.email} />],
        ['Phone', c.phone ? <SensitiveValue source={customersClient} id={c.id} path="phone" label="phone" value={c.phone} /> : '—'],
        ['Shopify customer ID', c.shopify_customer_id ?? '—'],
        ['First order', c.first_order_at ? formatDateTime(c.first_order_at) : '—'], ['Last order', c.last_order_at ? formatDateTime(c.last_order_at) : '—'],
      ]} />) },
    { id: 'orders', label: 'Orders', count: orders, render: () => <OrderList scope={scope} emptyTitle="No order of theirs" /> },
    { id: 'addresses', label: 'Addresses', count: q.data?.addresses.length, render: () => <Addresses items={q.data?.addresses ?? []} /> },
    { id: 'history', label: 'History', render: () => <RecordHistory resource={customersClient} id={c.id} version={c.version} /> },
  ]
  return (
    <RecordSheet title={c.name ?? c.email} subtitle={c.name ? c.email : 'Customer'} record={{ type: 'sales.customer', key: c.id }} size="xl"
      loading={!q.data && !q.error} error={q.error} refresh={refresh} facts={facts} tabs={tabs}
      {...(host ? {} : { tab: ownTab, onTabChange: setOwnTab })} />
  )
}
