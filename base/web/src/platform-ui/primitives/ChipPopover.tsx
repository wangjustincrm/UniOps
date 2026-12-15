import * as RP from '@radix-ui/react-popover'
import { Check, ChevronDown, Lock } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '../lib/cn'

export interface ChipChoice {
  value: string
  label: string
  /** A line under the label (what this choice means). */
  hint?: string
}

export interface ChipPopoverProps {
  /** What the chip shows: the current state, short. */
  children: ReactNode
  /** The chip's accessible name (the state in words, and what it is for). */
  label: string
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Choices the popover offers; the chosen one is ticked. */
  choices?: ChipChoice[]
  value?: string
  onChoose?: (value: string) => void
  /** The way to more than the choices (e.g. "Conditions…": a side panel). */
  more?: { label: string; onSelect: () => void }
  /** Locked: the chip still shows its value and opens to say why it cannot change (tap, click or Enter). */
  lockedReason?: string | null
  /** Light colours for the state (e.g. green for "everything"); absent: neutral. */
  tone?: string
  /** -1 inside a grid cell (the cell holds the focus; Enter opens the chip). */
  tabIndex?: number
  /** Anything else under the choices. */
  extra?: ReactNode
  className?: string
}

/** A summary chip that opens a small popover of choices beside it (≈ a cell's "View: Own ▾"): the table stays calm, the
 *  detail is one click or Enter away. Controlled, so a grid can open it from the keyboard. A locked chip opens to its
 *  reason instead of its choices. */
export function ChipPopover({ children, label, open, onOpenChange, choices = [], value, onChoose, more, lockedReason, tone, tabIndex, extra,
  className }: ChipPopoverProps) {
  return (
    <RP.Root open={open} onOpenChange={onOpenChange}>
      <RP.Trigger asChild>
        <button type="button" aria-label={label} tabIndex={tabIndex}
          className={cn('inline-flex max-w-full items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs',
            'focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600',
            tone ?? 'border-neutral-200 bg-neutral-50 text-neutral-700', lockedReason && 'cursor-help', className)}>
          {lockedReason && <Lock aria-hidden className="h-3 w-3 shrink-0" />}
          <span className="truncate">{children}</span>
          {!lockedReason && <ChevronDown aria-hidden className="h-3 w-3 shrink-0" />}
        </button>
      </RP.Trigger>
      <RP.Portal>
        <RP.Content align="start" sideOffset={4} aria-label={label}
          className="z-50 w-64 rounded-lg border border-neutral-200 bg-white p-1 text-sm shadow-lg focus:outline-none">
          {lockedReason ? (
            <p className="flex items-start gap-2 p-2 text-neutral-700"><Lock aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />{lockedReason}</p>
          ) : (
            <div role="menu" aria-label={label} className="flex flex-col">
              {choices.map((c) => (
                <button key={c.value} type="button" role="menuitemradio" aria-checked={c.value === value}
                  onClick={() => { onChoose?.(c.value); onOpenChange(false) }}
                  className="flex items-start gap-2 rounded-md px-2 py-1.5 text-left hover:bg-neutral-100 focus:bg-neutral-100 focus:outline-none">
                  <Check aria-hidden className={cn('mt-0.5 h-4 w-4 shrink-0', c.value === value ? 'text-primary-600' : 'invisible')} />
                  <span className="flex flex-col">
                    <span>{c.label}</span>
                    {c.hint && <span className="text-xs text-neutral-500">{c.hint}</span>}
                  </span>
                </button>
              ))}
              {more && (
                <button type="button" role="menuitem" onClick={() => { onOpenChange(false); more.onSelect() }}
                  className={cn('rounded-md px-2 py-1.5 pl-8 text-left text-primary-700 hover:bg-neutral-100 focus:bg-neutral-100 focus:outline-none',
                    choices.length > 0 && 'mt-1 border-t border-neutral-100')}>
                  {more.label}
                </button>
              )}
              {extra}
            </div>
          )}
        </RP.Content>
      </RP.Portal>
    </RP.Root>
  )
}
