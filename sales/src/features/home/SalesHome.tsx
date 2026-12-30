import { useState } from 'react'
import { Callout, Hint, PageHeader, QueryState, Stack, useLookup, useRefresh } from '@/platform-ui'
import { NeedsAttention } from '@/features/health/NeedsAttention'
import { SELL_IN_KPIS } from './homeConfig'
import { KpiCards } from './KpiCards'
import { OnlineSection } from './OnlineSection'
import { fetchOverview, type Days, type OverviewPeriod } from './overviewApi'
import { useOpenOrders } from './overviewLinks'
import { PeriodPicker } from './PeriodPicker'
import { SellInSection } from './SellInSection'

/** Sales → Home (user 2026-12-15): the period's sell-in and online store against the previous period and last year,
 *  the weeks by channel, channels and products — then what needs attention. Every number opens its orders. */
export function SalesHome() {
  const [period, setPeriod] = useState<OverviewPeriod>('ytd')
  const [days, setDays] = useState<Days | null>(null)
  const key = ['sales', 'reports', 'overview', period, days?.from ?? '', days?.to ?? '']
  const q = useLookup(key, () => fetchOverview(period, days), { errors: 'inline', staleTime: 60_000 })
  useRefresh(q, { queryKey: key, compare: () => ({ text: null }) })
  const open = useOpenOrders(q.data)

  return (
    <Stack gap={6}>
      <PageHeader title="Sales" help="page:home" />
      <PeriodPicker period={period} days={days} onChange={(p, d) => { setPeriod(p); setDays(d) }} />
      <QueryState q={q} skeleton="h-60">
        {(o) => (
          <Stack gap={6}>
            <Stack gap={2}>
              <Hint>
                {o.current.from} – {o.current.to}
                {o.previous ? `, against ${o.previous.from} – ${o.previous.to}` : ''} and last year {o.last_year.from} – {o.last_year.to}.
                Orders count on their order date; Draft and Cancelled are left out. Value is before shipping and taxes: online
                orders net of refunds, retail orders at the PO price. Units are EA ordered net of returns.
              </Hint>
              {o.currencies.length > 1 && (
                <Callout tone="warning" title="Several currencies">
                  These days hold orders in {o.currencies.join(' and ')}: values are shown per currency, never added together, and
                  the charts show cases.
                </Callout>
              )}
              <KpiCards o={o} kpis={SELL_IN_KPIS} label="Sell-in KPIs" onOpen={() => open('All channels', o.current)} />
            </Stack>
            <SellInSection o={o} />
            <OnlineSection o={o} />
          </Stack>
        )}
      </QueryState>
      <NeedsAttention />
    </Stack>
  )
}
