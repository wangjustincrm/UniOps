import type { CurrentStep } from '@/types'
import { formatDateTime } from '@/lib/utils'

function daysSince(iso: string): number {
  const ms = Date.now() - new Date(iso).getTime()
  return Math.max(0, Math.floor(ms / 86_400_000))
}

/** Muted subtext shown under the status badge for in-review rows:
 *  "GM / OPM · Zhang San · 3d"  or  "Finance BP · 3d" (role pool, no assignee).
 *  Wraps to at most two lines (full text on hover) so a list fits the card
 *  at desktop width (ISS-0322). */
export function CurrentStepHint({ current_step }: { current_step?: CurrentStep | null }) {
  if (!current_step) return null
  const { label, approver_name, since } = current_step
  const parts = [label]
  if (approver_name) parts.push(approver_name)
  parts.push(`${daysSince(since)}d`)
  return (
    <div
      className="mt-1 line-clamp-2 max-w-44 break-words text-2xs leading-tight text-fg-muted"
      title={`Awaiting ${label}${approver_name ? ` (${approver_name})` : ''} since ${formatDateTime(since)}`}
    >
      {parts.join(' · ')}
    </div>
  )
}
