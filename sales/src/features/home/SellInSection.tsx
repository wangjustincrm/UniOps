import { useMemo, useState } from 'react'
import {
  Button, Cluster, DeltaBadge, Stack, Hint, LocalTable, Section, StackedBarChart, formatNumber, type BarColumn, type ColumnDef,
} from '@/platform-ui'
import type { ChannelRow, Overview, ProductRow } from './overviewApi'
import { channelFilter, itemFilter, moneyNumber, moneyText, pct, useOpenOrders } from './overviewLinks'
import { weeklyBars, type Measure } from './homeCharts'
import { basisText } from './homeConfig'

type Row = ChannelRow | ProductRow
function measureColumns<T extends Row>(name: string, onOpen: (r: T) => void): ColumnDef<T, unknown>[] {
  return [
    { id: 'name', header: name, accessorFn: (r) => r.name, cell: ({ row: { original: r } }) => (
      <Button size="sm" variant="ghost" className="h-auto px-0 text-left text-primary-700 underline-offset-2 hover:underline"
        aria-label={`Open the orders: ${r.name}`} onClick={() => onOpen(r)}>{r.name}</Button>) },
    { id: 'orders', header: 'Orders', accessorFn: (r) => r.current.orders, cell: ({ row }) => formatNumber(row.original.current.orders) },
    { id: 'ea', header: 'Units (EA)', accessorFn: (r) => r.current.ea, cell: ({ row }) => formatNumber(row.original.current.ea) },
    { id: 'cases', header: 'Cases', accessorFn: (r) => r.current.cases, cell: ({ row }) => formatNumber(Math.round(row.original.current.cases)) },
    { id: 'value', header: 'Value', accessorFn: (r) => moneyNumber(r.current) ?? 0, cell: ({ row }) => moneyText(row.original.current) },
    { id: 'share', header: '% of total', accessorFn: (r) => r.share ?? 0, cell: ({ row }) => pct(row.original.share) },
    { id: 'ly', header: 'vs LY', accessorFn: (r) => moneyNumber(r.last_year) ?? 0, cell: ({ row: { original: r } }) => (
      <DeltaBadge current={moneyNumber(r.current)} base={moneyNumber(r.last_year)} label="" title={`last year: ${moneyText(r.last_year)}`} />) },
  ]
}

/** Sell-in: the weekly bars by channel (value or cases), and the period's channels and products against last year.
 *  Every bar, segment and row opens its orders. */
export function SellInSection({ o }: { o: Overview }) {
  const [measure, setMeasure] = useState<Measure>(o.currencies.length > 1 ? 'cases' : 'value')
  const open = useOpenOrders(o)
  const { series, columns } = useMemo(() => weeklyBars(o, measure), [o, measure])
  const names = new Map(o.channel_order.map((c) => [c.key, c]))
  const openWeek = (c: BarColumn, key?: string) => {
    const days = { from: c.key, to: o.weeks.find((w) => w.start === c.key)!.end }
    const ch = key ? names.get(key) : undefined
    if (ch) open(ch.name, days, channelFilter(ch))
    else open('All channels', days)
  }
  const channelCols = measureColumns<ChannelRow>('Channel', (r) => open(r.name, o.current, channelFilter(r)))
  const productCols = measureColumns<ProductRow>('Product', (r) => (r.item_code ? open(r.name, o.current, itemFilter(r.item_code, r.name)) : open('All products', o.current)))
  const fmt = (n: number) => (measure === 'value' ? `$${formatNumber(Math.round(n))}` : `${formatNumber(Math.round(n))} cases`)
  return (
    <Section title="Sell-in" level={2}>
      <Hint as="p">{basisText(o.basis.sell_in)}</Hint>
      <Cluster gap={2} justify="between">
        <Hint>Weeks start on Sunday; the period is shaded. Cases are EA ÷ the item&apos;s case.</Hint>
        <Cluster gap={1} role="group" aria-label="Measure">
          {(['value', 'cases'] as const).map((m) => (
            <Button key={m} size="sm" variant={measure === m ? 'primary' : 'secondary'} aria-pressed={measure === m}
              disabled={m === 'value' && o.currencies.length > 1} onClick={() => setMeasure(m)}>{m === 'value' ? 'Value' : 'Cases'}</Button>
          ))}
        </Cluster>
      </Cluster>
      <StackedBarChart label={`Weekly sell-in by channel (${measure})`} series={series} columns={columns} format={fmt} onOpen={openWeek} />
      <Stack gap={4}>
        <LocalTable<ChannelRow> ariaLabel="Sell-in by channel" columns={channelCols} rows={o.channels} rowKey={(r) => r.key}
          onRowClick={(r) => open(r.name, o.current, channelFilter(r))} emptyTitle="No sale in these days" />
        <LocalTable<ProductRow> ariaLabel="Sell-in by product" columns={productCols} rows={o.products} rowKey={(r) => r.item_code ?? '-'}
          onRowClick={(r) => r.item_code && open(r.name, o.current, itemFilter(r.item_code, r.name))} emptyTitle="No sale in these days" />
      </Stack>
    </Section>
  )
}
