import { useId, type ReactNode } from 'react'
import { cn } from '../lib/cn'

export interface RadioChoice {
  value: string
  label: string
  /** A short note under the choice: what it means. */
  note?: string
  disabled?: boolean
  /** Shown under the choice while it is the one chosen (its value). */
  children?: ReactNode
}

/** One of several choices, each on its own line with a note under it: a choice that needs explaining. Native radio
 *  buttons (one tab stop, the arrow keys choose). A few short choices without notes: Segmented. */
export function RadioList({ value, onChange, options, label, hideLabel, disabled, className }: {
  value: string | null; onChange: (v: string) => void; options: RadioChoice[]
  /** The question; read first by a screen reader. */
  label: string
  hideLabel?: boolean; disabled?: boolean; className?: string
}) {
  const name = useId()
  return (
    <fieldset className={cn('min-w-0', className)} disabled={disabled} data-radio-list>
      <legend className={cn('mb-1 text-sm font-medium text-neutral-700', hideLabel && 'sr-only')}>{label}</legend>
      <div className="flex flex-col gap-2">
        {options.map((o) => {
          const note = `${name}-${o.value}-note`
          return (
            <div key={o.value}>
              <label className={cn('flex items-start gap-2 text-sm text-neutral-900', o.disabled || disabled ? 'opacity-50' : 'cursor-pointer')}>
                <input type="radio" name={name} value={o.value} checked={o.value === value} disabled={o.disabled}
                  aria-describedby={o.note ? note : undefined} onChange={() => onChange(o.value)}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-primary-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600" />
                <span className="min-w-0 break-words">{o.label}</span>
              </label>
              {o.note && <p id={note} className="ml-6 text-xs text-neutral-600">{o.note}</p>}
              {o.children && o.value === value && <div className="ml-6 mt-1.5">{o.children}</div>}
            </div>
          )
        })}
      </div>
    </fieldset>
  )
}
