import { Button, Cluster } from '@/platform-ui'
import type { Measure } from './homeCharts'

/** Value or cases for a section's weekly bars (value is off when the days hold several currencies). */
export function MeasureSwitch({ measure, onChange, several }: { measure: Measure; onChange: (m: Measure) => void; several: boolean }) {
  return (
    <Cluster gap={1} role="group" aria-label="Measure">
      {(['value', 'cases'] as const).map((m) => (
        <Button key={m} size="sm" variant={measure === m ? 'primary' : 'secondary'} aria-pressed={measure === m}
          disabled={m === 'value' && several} onClick={() => onChange(m)}>{m === 'value' ? 'Value' : 'Cases'}</Button>
      ))}
    </Cluster>
  )
}
