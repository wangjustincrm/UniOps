import { Button, Cluster, DateRangeField } from '@/platform-ui'
import type { Days, OverviewPeriod } from './overviewApi'
import { PERIODS } from './homeConfig'


/** The period of Home: a few set ones (weeks start on Sunday) or days of one's own. */
export function PeriodPicker({ period, days, onChange }: {
  period: OverviewPeriod; days: Days | null; onChange: (period: OverviewPeriod, days: Days | null) => void
}) {
  return (
    <Cluster gap={2} align="center">
      <Cluster gap={1} role="group" aria-label="Period">
        {PERIODS.filter((p) => p.value !== 'custom').map((p) => (
          <Button key={p.value} size="sm" variant={period === p.value ? 'primary' : 'secondary'} aria-pressed={period === p.value}
            onClick={() => onChange(p.value, null)}>{p.label}</Button>
        ))}
      </Cluster>
      <DateRangeField label="Custom days" placeholder="Custom days" value={period === 'custom' && days ? days : { from: null, to: null }}
        onChange={(v) => (v.from ? onChange('custom', { from: v.from, to: v.to ?? v.from }) : onChange('ytd', null))} />
    </Cluster>
  )
}
