import { useMemo, useState } from 'react'
import {
  Button, Callout, Cluster, DeltaBadge, Hint, LocalTable, QueryState, Section, StackedBarChart, formatNumber, type BarColumn, type ColumnDef,
} from '@/platform-ui'
import { LINK, basisText, sourceName, type Kpi } from './homeConfig'
import { KpiCards } from './KpiCards'
import type { AllChannels, Days, OverviewPeriod, Strip } from './sectionsApi'
import { moneyNumber, moneyText, pct, sourceFilter, useOpenOrders, whole } from './overviewLinks'
import { weeklyBars, type Measure } from './homeCharts'
import { MeasureSwitch } from './MeasureSwitch'
import { useSection } from './useSection'

const SECTION_NAMES: Record<string, string> = { retail: 'Retail', online: 'Online' }
type Brand = AllChannels['brands'][number]

/** All channels (PLAN.md §2): the sales value and cans of Retail and Online together, each one's share, the brands,
 *  the weeks stacked by section, and the orders that are not sales. */
export function AllChannelsStrip({ period, days }: { period: OverviewPeriod; days: Days | null }) {
  const q = useSection('all', period, days)
  return (
    <Section title="All channels" level={2}>
      <QueryState q={q} skeleton="h-40">{(o) => <Body o={o} />}</QueryState>
    </Section>
  )
}

function Body({ o }: { o: AllChannels }) {
  const several = o.currencies.length > 1
  const [measure, setMeasure] = useState<Measure>(several ? 'cases' : 'value')
  const open = useOpenOrders(o.basis)
  const sales = sourceFilter(o.basis.sources, 'Sales channels')
  const share = (sec: string, span: 'current' | 'last_year') => {
    const s = o.sections.find((x) => x.section === sec)
    const total = moneyNumber(o.kpis[span])
    return s && total ? (moneyNumber(s[span]) ?? 0) / total : null
  }
  const kpis: Kpi<Strip>[] = [
    { key: 'value', label: 'Sales value', text: moneyText, num: moneyNumber },
    { key: 'cans', label: 'Cans sold (EA)', text: (m) => formatNumber(m.cans), num: (m) => m.cans },
    { key: 'cases', label: 'Cases', text: (m) => whole(m.cases), num: (m) => m.cases },
  ]
  const order = useMemo(() => o.sections.map((s) => ({ key: s.section, label: SECTION_NAMES[s.section] ?? s.section })), [o.sections])
  const { series, columns } = useMemo(() => weeklyBars(o.weeks, order, measure), [o.weeks, order, measure])
  const openWeek = (c: BarColumn) => open('All channels', { from: c.key, to: o.weeks.find((w) => w.start === c.key)!.end }, sales)
  const brandCols: ColumnDef<Brand, unknown>[] = [
    { id: 'brand', header: 'Brand', accessorFn: (r) => r.brand ?? 'No brand' },
    { id: 'cans', header: 'Cans (EA)', accessorFn: (r) => r.current.cans, cell: ({ row }) => formatNumber(row.original.current.cans) },
    { id: 'value', header: 'Value', accessorFn: (r) => moneyNumber(r.current) ?? 0, cell: ({ row }) => moneyText(row.original.current) },
    { id: 'share', header: '% of value', accessorFn: (r) => r.brand, cell: ({ row }) => {
      const t = moneyNumber(o.kpis.current)
      return pct(t ? (moneyNumber(row.original.current) ?? 0) / t : null)
    } },
    { id: 'ly', header: 'vs LY', accessorFn: (r) => moneyNumber(r.last_year) ?? 0, cell: ({ row: { original: r } }) => (
      <DeltaBadge current={moneyNumber(r.current)} base={moneyNumber(r.last_year)} label="" title={`last year: ${moneyText(r.last_year)}`} />) },
  ]
  const fmt = (n: number) => (measure === 'value' ? `$${whole(n)}` : `${whole(n)} cases`)
  return (
    <>
      <Hint as="p">{basisText(o.basis)}</Hint>
      {several && (
        <Callout tone="warning" title="Several currencies">
          These days hold sales in {o.currencies.join(' and ')}: values are shown per currency, never added together, and the
          charts show cases.
        </Callout>
      )}
      <KpiCards period={o.period} lastYear={o.last_year} spans={o.kpis} label="All channels KPIs"
        kpis={[...kpis, ...o.sections.map((s): Kpi<Strip> => ({
          key: s.section, label: `${SECTION_NAMES[s.section] ?? s.section} share`, text: () => pct(share(s.section, 'current')),
          num: () => null, noDelta: true, note: () => `${moneyText(s.current)} · last year ${pct(share(s.section, 'last_year'))}`,
        }))]}
        onOpen={() => open('All channels', o.current, sales)} />
      <Cluster gap={2} justify="between">
        <Hint>Weeks start on Sunday; the period is shaded.</Hint>
        <MeasureSwitch measure={measure} onChange={setMeasure} several={several} />
      </Cluster>
      <StackedBarChart label={`Weekly sales by section (${measure})`} series={series} columns={columns} format={fmt} onOpen={openWeek} />
      <LocalTable<Brand> ariaLabel="Sales by brand" columns={brandCols} rows={o.brands} rowKey={(r) => r.brand ?? '-'}
        emptyTitle="No sale in these days" />
      {o.not_in_sales.map((n) => (
        <Hint key={n.source} as="p">
          Not in sales:{' '}
          <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the orders not in sales: ${sourceName(n.source)}`}
            onClick={() => open(`Not in sales · ${sourceName(n.source)}`, o.current, sourceFilter([n.source], `Source ${sourceName(n.source)}`))}>
            {formatNumber(n.ea)} EA on {formatNumber(n.orders)} {sourceName(n.source).toLowerCase()} orders
          </Button>{' '}
          (gifts, extra shipments, internal): shipped, never counted as sales.
        </Hint>
      ))}
    </>
  )
}
