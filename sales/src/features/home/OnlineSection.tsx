import { useMemo } from 'react'
import {
  Button, Columns, Hint, LineChart, LocalTable, Section, StackedBarChart, formatMoney, formatNumber, type ColumnDef,
} from '@/platform-ui'
import { ONLINE_KPIS, basisText } from './homeConfig'
import { KpiCards } from './KpiCards'
import type { CityRow, OnlineProduct, Overview } from './overviewApi'
import { itemFilter, moneyNumber, moneyText, onlineFilter, pct, placeFilter, useOpenOrders } from './overviewLinks'
import { onlineLines, sizeBars } from './homeCharts'

const LINK = 'h-auto px-0 text-left text-primary-700 underline-offset-2 hover:underline'

/** The online store (Shopify): its KPIs, its weeks (sales; units by product), its products, order sizes and top cities.
 *  Every card, point, bar and row opens its orders. */
export function OnlineSection({ o }: { o: Overview }) {
  const open = useOpenOrders(o)
  const { points, sales, units } = useMemo(() => onlineLines(o), [o])
  const sizes = useMemo(() => sizeBars(o), [o])
  const openWeek = (_: unknown, i: number) => open('Online store', { from: o.weeks[i].start, to: o.weeks[i].end }, onlineFilter)
  const openProduct = (p: OnlineProduct) => (p.item_code ? open(`Online · ${p.name}`, o.current, onlineFilter, itemFilter(p.item_code, p.name)) : open('Online store', o.current, onlineFilter))
  const openCity = (c: CityRow) => open(`Online · ${c.name}`, o.current, onlineFilter, placeFilter(c.place_id, c.name))
  const productCols: ColumnDef<OnlineProduct, unknown>[] = [
    { id: 'name', header: 'Product', accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the online orders: ${r.name}`} onClick={() => openProduct(r)}>{r.name}</Button>) },
    { id: 'orders', header: 'Orders', accessorFn: (r) => r.orders, cell: ({ row }) => formatNumber(row.original.orders) },
    { id: 'value', header: 'Sales', accessorFn: (r) => moneyNumber(r) ?? 0, cell: ({ row }) => moneyText(row.original) },
    { id: 'share', header: '% of sales', accessorFn: (r) => r.share ?? 0, cell: ({ row }) => pct(row.original.share) },
    { id: 'ea', header: 'Units (EA)', accessorFn: (r) => r.ea, cell: ({ row }) => formatNumber(row.original.ea) },
    { id: 'size', header: 'Units / order', accessorFn: (r) => r.ea_per_order ?? 0, cell: ({ row }) => formatNumber(row.original.ea_per_order) },
    { id: 'aov', header: 'AOV', accessorFn: (r) => Number(r.aov ?? 0), cell: ({ row }) => (row.original.aov == null ? '—' : formatMoney(row.original.aov)) },
  ]
  const cityCols: ColumnDef<CityRow, unknown>[] = [
    { id: 'name', header: 'City', accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the online orders: ${r.name}`} onClick={() => openCity(r)}>
        {r.province ? `${r.name}, ${r.province}` : r.name}</Button>) },
    { id: 'ea', header: 'Units (EA)', accessorFn: (r) => r.ea, cell: ({ row }) => formatNumber(row.original.ea) },
    { id: 'orders', header: 'Orders', accessorFn: (r) => r.orders, cell: ({ row }) => formatNumber(row.original.orders) },
    { id: 'value', header: 'Sales', accessorFn: (r) => moneyNumber(r) ?? 0, cell: ({ row }) => moneyText(row.original) },
  ]
  const money = (n: number) => `$${formatNumber(Math.round(n))}`
  return (
    <Section title="Online store" level={2}>
      <Hint as="p">{basisText(o.basis.online)}</Hint>
      <KpiCards o={o} kpis={ONLINE_KPIS} label="Online store KPIs" onOpen={() => open('Online store', o.current, onlineFilter)} />
      <Hint>Sales are before shipping and taxes, net of refunds. A new customer is one whose first online order is in these days.</Hint>
      <Columns cols={1} lg={2} gap={4}>
        {o.currencies.length <= 1 && <LineChart label="Weekly online sales" points={points} series={sales} format={money} onOpen={openWeek} />}
        <LineChart label="Weekly online units by product (EA)" points={points} series={units} format={(n) => `${formatNumber(n)} EA`} onOpen={openWeek} />
      </Columns>
      <LocalTable<OnlineProduct> ariaLabel="Online sales by product" columns={productCols} rows={o.online.products}
        rowKey={(r) => r.item_code ?? '-'} onRowClick={openProduct} emptyTitle="No online order in these days" />
      <Columns cols={1} lg={2} gap={4}>
        <Section title="Order size (cans per order)" plain>
          <StackedBarChart label="Online orders by cans per order" height={180} series={sizes.series} columns={sizes.columns}
            format={(n) => `${formatNumber(n)} orders`} />
          <Hint>Paid units only: free samples and gifts are not counted.</Hint>
        </Section>
        <Section title="Top cities by units" plain>
          <LocalTable<CityRow> ariaLabel="Top cities" columns={cityCols} rows={o.online.cities} rowKey={(r) => String(r.place_id)}
            onRowClick={openCity} emptyTitle="No online order in these days" />
        </Section>
      </Columns>
    </Section>
  )
}
