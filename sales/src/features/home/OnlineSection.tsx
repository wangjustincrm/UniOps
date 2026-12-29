import { useMemo } from 'react'
import {
  Button, Columns, DeltaBadge, Hint, LineChart, LocalTable, QueryState, Section, StackedBarChart, formatMoney, formatNumber, type ColumnDef, type Filter,
} from '@/platform-ui'
import { LINK, basisText, sourceName, type Kpi } from './homeConfig'
import { KpiCards } from './KpiCards'
import type { CityRow, Days, Online, OnlineChannel, OnlineChannelMeasures, OnlineMeasures, OnlineProduct, OverviewPeriod } from './sectionsApi'
import {
  count, itemFilter, moneyNumber, moneyText, pct, pendingFilter, placeFilter, saleStatusFilter, sourceFilter, useOpenOrders,
} from './overviewLinks'
import { sizeBars, weeklyLines } from './homeCharts'
import { useSection } from './useSection'

const KPIS: Kpi<OnlineMeasures>[] = [
  { key: 'value', label: 'Net sales', text: moneyText, num: moneyNumber },
  { key: 'orders', label: 'Orders', text: (m) => formatNumber(m.orders), num: (m) => m.orders },
  { key: 'paid', label: 'Paid orders', text: (m) => formatNumber(m.paid_orders), num: (m) => m.paid_orders },
  { key: 'cans', label: 'Cans (EA)', text: (m) => formatNumber(m.cans), num: (m) => m.cans },
  { key: 'aov', label: 'AOV', text: (m) => (m.aov == null ? '—' : formatMoney(m.aov)), num: (m) => (m.aov == null ? null : Number(m.aov)) },
  { key: 'size', label: 'Cans per order', text: (m) => count(m.cans_per_order), num: (m) => m.cans_per_order },
]
const BUYERS: Kpi<OnlineChannelMeasures>[] = [
  { key: 'customers', label: 'Customers', text: (m) => count(m.customers), num: (m) => m.customers },
  { key: 'new', label: 'New customers', text: (m) => count(m.new_customers), num: (m) => m.new_customers },
]

/** Online (PLAN.md §2): Amazon and Shopify — the channels with their Pending and cancel rate, the weeks, the products
 *  with their brand and cans by channel, then what only our own store has (buyers, order sizes, cities). */
export function OnlineSection({ period, days }: { period: OverviewPeriod; days: Days | null }) {
  const q = useSection('online', period, days)
  return (
    <Section title="Online" level={2}>
      <QueryState q={q} skeleton="h-60">{(o) => <Body o={o} />}</QueryState>
    </Section>
  )
}

function Body({ o }: { o: Online }) {
  const open = useOpenOrders(o.basis)
  const online = sourceFilter(o.basis.sources, 'Online')
  /** A channel's sales: its source and, where only some statuses are sales (Amazon: Shipped), those. */
  const sales = (src: string): Filter[] => [sourceFilter([src], sourceName(src)), ...(o.basis.sale_only_in[src] ? [saleStatusFilter(o.basis.sale_only_in[src])] : [])]
  const openChannel = (c: OnlineChannel) => open(c.name, o.current, ...sales(c.source))
  const openPending = (c: OnlineChannel) => open(`${c.name} · Pending`, o.current, sourceFilter([c.source], sourceName(c.source)), pendingFilter(o.basis.sale_only_in[c.source] ?? []))
  const openProduct = (p: OnlineProduct) => open(`Online · ${p.name}`, o.current, online, itemFilter(p.item_code, p.name))
  const order = useMemo(() => o.channels.map((c) => ({ key: c.source, label: c.name })), [o.channels])
  const { points, lines } = useMemo(() => weeklyLines(o.weeks, order), [o.weeks, order])
  const openWeek = (_: unknown, i: number) => open('Online', { from: o.weeks[i].start, to: o.weeks[i].end }, online)
  const pending = o.channels.filter((c) => o.basis.sale_only_in[c.source] && c.current.pending_orders > 0)
  const channelCols: ColumnDef<OnlineChannel, unknown>[] = [
    { id: 'name', header: 'Channel', accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the orders: ${r.name}`} onClick={() => openChannel(r)}>{r.name}</Button>) },
    { id: 'orders', header: 'Orders', accessorFn: (r) => r.current.orders, cell: ({ row }) => formatNumber(row.original.current.orders) },
    { id: 'cans', header: 'Cans (EA)', accessorFn: (r) => r.current.cans, cell: ({ row }) => formatNumber(row.original.current.cans) },
    { id: 'value', header: 'Net sales', accessorFn: (r) => moneyNumber(r.current) ?? 0, cell: ({ row }) => moneyText(row.original.current) },
    { id: 'aov', header: 'AOV', accessorFn: (r) => Number(r.current.aov ?? 0), cell: ({ row }) => (row.original.current.aov == null ? '—' : formatMoney(row.original.current.aov)) },
    { id: 'size', header: 'Cans / order', accessorFn: (r) => r.current.cans_per_order ?? 0, cell: ({ row }) => count(row.original.current.cans_per_order) },
    { id: 'cancel', header: 'Cancelled', accessorFn: (r) => r.current.cancel_rate ?? 0,
      cell: ({ row: { original: { current: c } } }) => `${pct(c.cancel_rate)} (${formatNumber(c.cancelled_orders)})` },
    { id: 'pending', header: 'Pending', accessorFn: (r) => r.current.pending_orders, cell: ({ row: { original: r } }) => (
      o.basis.sale_only_in[r.source]
        ? <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the Pending orders: ${r.name}`} onClick={() => openPending(r)}>{formatNumber(r.current.pending_orders)}</Button>
        : '—') },
    { id: 'ly', header: 'vs LY', accessorFn: (r) => moneyNumber(r.last_year) ?? 0, cell: ({ row: { original: r } }) => (
      <DeltaBadge current={moneyNumber(r.current)} base={moneyNumber(r.last_year)} label="" title={`last year: ${moneyText(r.last_year)}`} />) },
  ]
  const productCols: ColumnDef<OnlineProduct, unknown>[] = [
    { id: 'name', header: 'Product', accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the online orders: ${r.name}`} onClick={() => openProduct(r)}>{r.name}</Button>) },
    { id: 'brand', header: 'Brand', accessorFn: (r) => r.brand ?? '—' },
    ...o.channels.map((c): ColumnDef<OnlineProduct, unknown> => (
      { id: `cans-${c.source}`, header: `${c.name} cans`, accessorFn: (r) => r.cans[c.source] ?? 0, cell: ({ row }) => formatNumber(row.original.cans[c.source] ?? 0) })),
    { id: 'cans', header: 'Total cans', accessorFn: (r) => r.current.cans, cell: ({ row }) => formatNumber(row.original.current.cans) },
    { id: 'value', header: 'Net sales', accessorFn: (r) => moneyNumber(r.current) ?? 0, cell: ({ row }) => moneyText(row.original.current) },
  ]
  const money = (n: number) => `$${formatNumber(Math.round(n))}`
  const marketing = o.marketing_items.reduce((t, m) => t + m.ea, 0)
  return (
    <>
      <Hint as="p">{basisText(o.basis)}</Hint>
      <KpiCards period={o.period} lastYear={o.last_year} spans={o.kpis} kpis={KPIS} label="Online KPIs" onOpen={() => open('Online', o.current, online)} />
      {pending.map((c) => (
        <Hint key={c.source} as="p">
          {c.name} Pending:{' '}
          <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the Pending orders: ${c.name}`} onClick={() => openPending(c)}>
            {formatNumber(c.current.pending_orders)} orders
          </Button>{' '}
          not {o.basis.sale_only_in[c.source].join(' or ')} yet: not in the sales above until they are.
        </Hint>
      ))}
      <LocalTable<OnlineChannel> ariaLabel="Online by channel" columns={channelCols} rows={o.channels} rowKey={(r) => r.source}
        onRowClick={openChannel} emptyTitle="No online order in these days" />
      {o.currencies.length <= 1 && <LineChart label="Weekly online net sales by channel" points={points} series={lines} format={money} onOpen={openWeek} />}
      <LocalTable<OnlineProduct> ariaLabel="Online by product" columns={productCols} rows={o.products} rowKey={(r) => r.item_code}
        onRowClick={openProduct} emptyTitle="No online order in these days" />
      {marketing > 0 && (
        <Hint as="p">
          Marketing items sent with orders (not cans): {formatNumber(marketing)} EA
          ({o.marketing_items.map((m) => `${m.name} ${formatNumber(m.ea)}`).join(', ')}).
        </Hint>
      )}
      <OwnStore o={o} open={open} />
    </>
  )
}

/** What only our own store has: its buyers, its orders by paid cans, its top cities. */
function OwnStore({ o, open }: { o: Online; open: ReturnType<typeof useOpenOrders> }) {
  const shop = o.channels.find((c) => o.own_store.sources.includes(c.source))
  const store = sourceFilter(o.own_store.sources, o.own_store.sources.map(sourceName).join(', '))
  const title = `${o.own_store.sources.map(sourceName).join(', ')} only`
  const sizes = useMemo(() => sizeBars(o.own_store.order_sizes), [o.own_store.order_sizes])
  const openCity = (c: CityRow) => open(`Online · ${c.name}`, o.current, store, placeFilter(c.place_id, c.name))
  const cityCols: ColumnDef<CityRow, unknown>[] = [
    { id: 'name', header: 'City', accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the online orders: ${r.name}`} onClick={() => openCity(r)}>
        {r.province ? `${r.name}, ${r.province}` : r.name}</Button>) },
    { id: 'cans', header: 'Cans (EA)', accessorFn: (r) => r.cans, cell: ({ row }) => formatNumber(row.original.cans) },
    { id: 'orders', header: 'Orders', accessorFn: (r) => r.orders, cell: ({ row }) => formatNumber(row.original.orders) },
    { id: 'value', header: 'Net sales', accessorFn: (r) => moneyNumber(r) ?? 0, cell: ({ row }) => moneyText(row.original) },
  ]
  return (
    <Section title={title} plain>
      {shop && (
        <KpiCards period={o.period} lastYear={o.last_year} spans={shop} kpis={BUYERS} label={`${title}: customers`}
          onOpen={() => open(shop.name, o.current, store)} />
      )}
      <Hint>A new customer is one whose first order is in these days.</Hint>
      <Columns cols={1} lg={2} gap={4}>
        <Section title="Order size (cans per order)" plain>
          <StackedBarChart label="Orders by cans per order" height={180} series={sizes.series} columns={sizes.columns}
            format={(n) => `${formatNumber(n)} orders`} />
          <Hint>Paid cans only: free samples and gifts are not counted.</Hint>
        </Section>
        <Section title="Top cities by cans" plain>
          <LocalTable<CityRow> ariaLabel="Top cities" columns={cityCols} rows={o.own_store.cities} rowKey={(r) => String(r.place_id)}
            onRowClick={openCity} emptyTitle="No order in these days" />
        </Section>
      </Columns>
    </Section>
  )
}
