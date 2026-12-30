import { Columns, DeltaBadge, Hint, StatCard, Stack } from '@/platform-ui'
import type { Days, OverviewPeriod, Spans } from './sectionsApi'
import { PERIODS, type Kpi } from './homeConfig'

/** A row of KPI cards, each with its change against the previous period (none for YTD) and last year; a card opens its
 *  orders. */
export function KpiCards<M>({ period, lastYear, spans, kpis, label, onOpen }: {
  period: OverviewPeriod; lastYear: Days; spans: Spans<M>; kpis: Kpi<M>[]; label: string; onOpen: () => void
}) {
  const p = PERIODS.find((x) => x.value === period)!
  const { current, previous, last_year: ly } = spans
  return (
    <Columns as="section" aria-label={label} cols={2} md={3} lg={kpis.length > 4 ? 6 : 4}>
      {kpis.map((k) => (
        <StatCard key={k.key} label={k.label} count={k.text(current)} onOpen={onOpen}>
          <Stack gap={0}>
            {!k.noDelta && previous && <DeltaBadge current={k.num(current)} base={k.num(previous)} label={p.prev} title={p.prevLong} />}
            {!k.noDelta && <DeltaBadge current={k.num(current)} base={k.num(ly)} label="vs LY" title={`last year (${lastYear.from} – ${lastYear.to})`} />}
            {k.note?.(current) && <Hint>{k.note(current)}</Hint>}
          </Stack>
        </StatCard>
      ))}
    </Columns>
  )
}
