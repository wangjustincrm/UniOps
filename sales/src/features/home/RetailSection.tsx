import { useMemo, useState } from 'react'
import {
  Button, Cluster, DeltaBadge, Hint, LocalTable, QueryState, Section, StackedBarChart, formatMoney, formatNumber, type BarColumn, type ColumnDef,
} from '@/platform-ui'
import { LINK, basisText, type Kpi } from './homeConfig'
import { KpiCards } from './KpiCards'
import type { Days, OverviewPeriod, Retail, RetailChannel, RetailDc, RetailMeasures, RetailProduct } from './sectionsApi'
import { channelFilter, groupFilter, itemFilter, moneyNumber, moneyText, pct, sourceFilter, useOpenOrders, whole } from './overviewLinks'
import { weeklyBars, type Measure } from './homeCharts'
import { MeasureSwitch } from './MeasureSwitch'
import { useSection } from './useSection'

const KPIS: Kpi<RetailMeasures>[] = [
  { key: 'value', label: 'PO value', text: moneyText, num: moneyNumber },
  { key: 'orders', label: 'POs', text: (m) => formatNumber(m.orders), num: (m) => m.orders },
  { key: 'cases', label: 'Cases', text: (m) => whole(m.cases), num: (m) => m.cases },
  { key: 'cans', label: 'Cans (EA)', text: (m) => formatNumber(m.cans), num: (m) => m.cans },
  { key: 'avg', label: 'Average PO', text: (m) => (m.average_order == null ? '—' : formatMoney(m.average_order)),
    num: (m) => (m.average_order == null ? null : Number(m.average_order)) },
  { key: 'shipped', label: 'Shipped value', text: (m) => moneyText({ value: m.shipped_value, values: m.shipped_values }),
    num: (m) => moneyNumber({ value: m.shipped_value }) },
]

const nameCell = <T,>(label: (r: T) => string, onOpen: (r: T) => void): ColumnDef<T, unknown>['cell'] =>
  ({ row: { original: r } }) => (
    <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the orders: ${label(r)}`} onClick={() => onOpen(r)}>{label(r)}</Button>)
const measureCols = <T extends { current: RetailMeasures }>(): ColumnDef<T, unknown>[] => [
  { id: 'orders', header: 'POs', accessorFn: (r) => r.current.orders, cell: ({ row }) => formatNumber(row.original.current.orders) },
  { id: 'cases', header: 'Cases', accessorFn: (r) => r.current.cases, cell: ({ row }) => whole(row.original.current.cases) },
  { id: 'value', header: 'PO value', accessorFn: (r) => moneyNumber(r.current) ?? 0, cell: ({ row }) => moneyText(row.original.current) },
  { id: 'shipped', header: 'Shipped value', accessorFn: (r) => moneyNumber({ value: r.current.shipped_value }) ?? 0,
    cell: ({ row: { original: { current: c } } }) => moneyText({ value: c.shipped_value, values: c.shipped_values }) },
]
const lyCol = <T extends { current: RetailMeasures; last_year: RetailMeasures }>(): ColumnDef<T, unknown> => (
  { id: 'ly', header: 'vs LY', accessorFn: (r) => moneyNumber(r.last_year) ?? 0, cell: ({ row: { original: r } }) => (
    <DeltaBadge current={moneyNumber(r.current)} base={moneyNumber(r.last_year)} label="" title={`last year: ${moneyText(r.last_year)}`} />) })

/** Retail (PLAN.md §2): EDI purchase orders at the PO price — the weeks by retailer, the retailers with their DCs (open a
 *  row's details), the products with their brand. Every card, bar and row opens its orders. */
export function RetailSection({ period, days }: { period: OverviewPeriod; days: Days | null }) {
  const q = useSection('retail', period, days)
  return (
    <Section title="Retail" level={2}>
      <QueryState q={q} skeleton="h-60">{(o) => <Body o={o} />}</QueryState>
    </Section>
  )
}

function Body({ o }: { o: Retail }) {
  const several = o.currencies.length > 1
  const [measure, setMeasure] = useState<Measure>(several ? 'cases' : 'value')
  const open = useOpenOrders(o.basis)
  const retail = sourceFilter(o.basis.sources, 'Retail purchase orders')
  const order = useMemo(() => o.channels.map((c) => ({ key: c.key, label: c.name })), [o.channels])
  const { series, columns } = useMemo(() => weeklyBars(o.weeks, order, measure), [o.weeks, order, measure])
  const names = new Map(o.channels.map((c) => [c.key, c.name]))
  const openWeek = (c: BarColumn, key?: string) => {
    const d = { from: c.key, to: o.weeks.find((w) => w.start === c.key)!.end }
    if (key && names.has(key)) open(names.get(key)!, d, retail, channelFilter(key, names.get(key)!))
    else open('Retail', d, retail)
  }
  const openChannel = (r: RetailChannel) => open(r.name, o.current, retail, channelFilter(r.key, r.name))
  const openDc = (r: RetailDc) => open(r.name, o.current, retail, groupFilter(r.node_id, r.name))
  const openProduct = (r: RetailProduct) => open(`Retail · ${r.name}`, o.current, retail, itemFilter(r.item_code, r.name))
  const channelCols: ColumnDef<RetailChannel, unknown>[] = [
    { id: 'name', header: 'Retailer', accessorFn: (r) => r.name, cell: nameCell<RetailChannel>((r) => r.name, openChannel) },
    ...measureCols<RetailChannel>(),
    { id: 'share', header: '% of retail', accessorFn: (r) => r.share ?? 0, cell: ({ row }) => pct(row.original.share) },
    lyCol<RetailChannel>(),
  ]
  const dcCols: ColumnDef<RetailDc, unknown>[] = [
    { id: 'name', header: 'DC', accessorFn: (r) => r.name, cell: nameCell<RetailDc>((r) => r.name, openDc) },
    ...measureCols<RetailDc>(),
  ]
  const productCols: ColumnDef<RetailProduct, unknown>[] = [
    { id: 'name', header: 'Product', accessorFn: (r) => r.name, cell: nameCell<RetailProduct>((r) => r.name, openProduct) },
    { id: 'brand', header: 'Brand', accessorFn: (r) => r.brand ?? '—' },
    ...measureCols<RetailProduct>(),
    { id: 'share', header: '% of retail', accessorFn: (r) => r.share ?? 0, cell: ({ row }) => pct(row.original.share) },
    lyCol<RetailProduct>(),
  ]
  const fmt = (n: number) => (measure === 'value' ? `$${whole(n)}` : `${whole(n)} cases`)
  return (
    <>
      <Hint as="p">{basisText(o.basis)}</Hint>
      <KpiCards period={o.period} lastYear={o.last_year} spans={o.kpis} kpis={KPIS} label="Retail KPIs" onOpen={() => open('Retail', o.current, retail)} />
      <Cluster gap={2} justify="between">
        <Hint>Shipped value: each line&apos;s PO amount for what shipped. Cases are cans ÷ the item&apos;s case.</Hint>
        <MeasureSwitch measure={measure} onChange={setMeasure} several={several} />
      </Cluster>
      <StackedBarChart label={`Weekly retail by retailer (${measure})`} series={series} columns={columns} format={fmt} onOpen={openWeek} />
      <LocalTable<RetailChannel> ariaLabel="Retail by retailer" columns={channelCols} rows={o.channels} rowKey={(r) => r.key}
        onRowClick={openChannel} emptyTitle="No purchase order in these days"
        expand={(r) => (r.dcs.length ? (
          <LocalTable<RetailDc> ariaLabel={`${r.name} by DC`} columns={dcCols} rows={r.dcs} rowKey={(d) => d.node_id} onRowClick={openDc} />
        ) : null)} />
      <LocalTable<RetailProduct> ariaLabel="Retail by product" columns={productCols} rows={o.products} rowKey={(r) => r.item_code}
        onRowClick={openProduct} emptyTitle="No purchase order in these days" />
    </>
  )
}
