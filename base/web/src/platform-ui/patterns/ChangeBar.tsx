import { useState, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import { Input } from '../primitives/shell'
import { useReportUnsaved } from '../primitives/unsaved'
import { Button } from '../primitives/shell'
import { ActionButton } from './ActionButton'
import { FormDialog } from './FormDialog'

export interface ChangeLine {
  id: string
  /** The change in words ("+ Company › View (All)", "Contact › View narrowed: All → Own"). */
  text: string
  kind?: 'add' | 'remove' | 'change'
  /** The server refused this one: its words. */
  refused?: string | null
}

export interface ChangeBarProps {
  changes: ChangeLine[]
  onDiscard: () => void
  /** Save every change as one, with the reason. Throw to keep the changes (the failure is said in the status row). */
  onSave: (reason: string) => Promise<unknown> | unknown
  /** The key Save needs (ActionButton's). */
  permission?: string
  errorMessages?: Record<string, string>
  /** "Review changes": what the dialog shows (e.g. a DiffTable). Absent: every change in words. */
  review?: ReactNode
  /** Why Save is not possible now (beside "say why"). */
  disabledReason?: string | null
  /** How many change lines the bar itself shows before "and N more" (default 3). */
  shown?: number
  className?: string
}

const MARK = { add: '+', remove: '−', change: '~' } as const

/** The sticky bar of a screen's unsaved changes (≈ a profile's Update / Cancel): the count and each change in words,
 *  Discard, Review and one Save with a required reason — everything goes as one change. While there are changes,
 *  leaving the screen asks first (the unsaved-changes guard). Nothing is shown when nothing changed. */
export function ChangeBar({ changes, onDiscard, onSave, permission, errorMessages, review, disabledReason, shown = 3, className }: ChangeBarProps) {
  const [reason, setReason] = useState('')
  const [reviewing, setReviewing] = useState(false)
  useReportUnsaved(changes.length > 0)
  if (changes.length === 0) return null
  const refused = changes.filter((c) => c.refused).length
  const line = (c: ChangeLine) => (
    <li key={c.id} className={cn('truncate', c.refused && 'text-danger-700')}>
      <span aria-hidden className="mr-1 font-mono">{MARK[c.kind ?? 'change']}</span>{c.text}
      {c.refused && <span className="ml-1">— refused: {c.refused}</span>}
    </li>
  )
  const count = `${changes.length} unsaved change${changes.length === 1 ? '' : 's'}${refused ? `, ${refused} refused` : ''}`
  return (
    <section aria-label="Unsaved changes"
      className={cn('sticky bottom-0 z-30 flex flex-col gap-2 border-t-4 border-primary-600 bg-white p-3 shadow-[0_-4px_12px_rgba(0,0,0,0.06)]', className)}>
      <p className="text-sm font-semibold text-neutral-900" aria-live="polite">{count}</p>
      <ul className="flex flex-col text-sm text-neutral-700">
        {changes.slice(0, shown).map(line)}
        {changes.length > shown && <li className="text-neutral-500">and {changes.length - shown} more</li>}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Reason for these changes (required)" placeholder="Reason (required)" value={reason} maxLength={1000}
          onChange={(e) => setReason(e.target.value)} className="min-w-48 flex-1" />
        <Button type="button" variant="secondary" size="sm" onClick={() => { setReason(''); onDiscard() }}>Discard</Button>
        <Button type="button" variant="secondary" size="sm" onClick={() => setReviewing(true)}>Review changes</Button>
        <ActionButton size="sm" permission={permission} whenDenied="disable" errorMessages={errorMessages} done="Saved"
          disabled={!!disabledReason || reason.trim().length < 3}
          disabledReason={disabledReason ?? 'Say why first (a few words).'}
          onAction={async () => { await onSave(reason.trim()); setReason('') }}>Save</ActionButton>
      </div>
      {reviewing && (
        <FormDialog open onOpenChange={setReviewing} wide title="Review changes" description={`${count}: saved together, with one reason.`}>
          {review ?? <ul className="flex flex-col gap-1 text-sm">{changes.map(line)}</ul>}
        </FormDialog>
      )}
    </section>
  )
}
