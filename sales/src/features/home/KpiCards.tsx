import { Columns, DeltaBadge, StatCard, Stack } from '@/platform-ui'
import type { Overview } from './overviewApi'
import { PERIODS, type Kpi } from './homeConfig'

/** A row of KPI cards, each with its change against the previous period and last year; a card opens its orders. */
export function KpiCards({ o, kpis, label, onOpen }: { o: Overview; kpis: Kpi[]; label: string; onOpen: () => void }) {
  const p = PERIODS.find((x) => x.value === o.period)!
  const { current, previous, last_year: ly } = o.kpis
  return (
    <Columns as="section" aria-label={label} cols={2} md={3} lg={kpis.length > 4 ? 6 : 4}>
      {kpis.map((k) => (
        <StatCard key={k.key} label={k.label} count={k.text(current)} onOpen={onOpen}>
          <Stack gap={0}>
            {previous && <DeltaBadge current={k.num(current)} base={k.num(previous)} label={p.prev} title={p.prevLong} />}
            <DeltaBadge current={k.num(current)} base={k.num(ly)} label="vs LY" title={`last year (${o.last_year.from} – ${o.last_year.to})`} />
          </Stack>
        </StatCard>
      ))}
    </Columns>
  )
}
