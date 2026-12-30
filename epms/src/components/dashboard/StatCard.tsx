import { cn, kpiValueText } from '@/lib/utils'
import { cardClass } from '@uniops/shell'

interface StatCardProps {
  title: string
  value: string | number
  subtitle?: string
  trend?: 'up' | 'down' | 'neutral'
  alert?: boolean
  className?: string
}

export function StatCard({ title, value, subtitle, alert, className }: StatCardProps) {
  return (
    <div
      className={cn(
        cn(cardClass({ inset: true }), 'px-5 py-4'),
        alert ? 'border-danger-line bg-danger-soft' : 'border-line',
        className
      )}
    >
      <p className="text-xs font-medium text-fg-muted">{title}</p>
      <p
        className={cn(
          'mt-1 text-2xl font-semibold tabular-nums',
          alert ? 'text-danger-fg' : 'text-fg'
        )}
      >
        {/* Amounts from the server come as "CAD 553.70"; shown "CA$553.70" (ISS-0307). */}
        {kpiValueText(value)}
      </p>
      {subtitle && (
        <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>
      )}
    </div>
  )
}
