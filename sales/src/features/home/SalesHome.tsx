import { useState } from 'react'
import { PageHeader, Stack } from '@/platform-ui'
import { NeedsAttention } from '@/features/health/NeedsAttention'
import { AllChannelsStrip } from './AllChannelsStrip'
import { OnlineSection } from './OnlineSection'
import { PeriodPicker } from './PeriodPicker'
import { RetailSection } from './RetailSection'
import type { Days, OverviewPeriod } from './sectionsApi'

/** Sales → Home (PLAN.md §2, user 2026-12-29): one period for the page; All channels, then Retail, then Online, each read
 *  on its own and each saying what it counts; then what needs attention. Every number opens its orders. */
export function SalesHome() {
  const [period, setPeriod] = useState<OverviewPeriod>('ytd')
  const [days, setDays] = useState<Days | null>(null)
  return (
    <Stack gap={6}>
      <PageHeader title="Sales" help="page:home" />
      <PeriodPicker period={period} days={days} onChange={(p, d) => { setPeriod(p); setDays(d) }} />
      <AllChannelsStrip period={period} days={days} />
      <RetailSection period={period} days={days} />
      <OnlineSection period={period} days={days} />
      <NeedsAttention />
    </Stack>
  )
}
