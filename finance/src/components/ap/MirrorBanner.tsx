/**
 * When the NC payables mirror last synced and whether it tied out against NC
 * (FIN-SYNC-34) — the same strip AP Reconciliation shows, for the other pages
 * built on that mirror (AP Subledger Health, AP Duplicate Invoices).
 */
import { AlertTriangle, CheckCircle2 } from 'lucide-react'
import { cn, formatDateTime } from '@/lib/utils'

export interface MirrorState {
  synced_at: string | null
  tie_out_ok: boolean | null
}

export const MIRROR_NEVER_SYNCED = 'The NC mirror has never been synced, so these results may be incomplete.'

export function MirrorBanner({ mirror }: { mirror: MirrorState | undefined }) {
  if (!mirror) return null
  const warn = mirror.tie_out_ok === false || !mirror.synced_at
  return (
    <div className={cn(
      'mb-4 flex flex-wrap items-center gap-2 rounded-lg border px-4 py-2.5 text-sm',
      warn
        ? 'border-danger-line bg-danger-soft text-danger-fg'
        : 'border-line bg-surface-subtle text-fg-secondary')}>
      {warn
        ? <AlertTriangle className="h-4 w-4 shrink-0" />
        : <CheckCircle2 className="h-4 w-4 shrink-0 text-primary-700" />}
      {mirror.synced_at ? (
        <span>
          NC mirror as of <strong>{formatDateTime(mirror.synced_at)}</strong>
          {mirror.tie_out_ok === false
            ? ' — it does NOT tie out against NC, so these figures may be incomplete.'
            : ' — tied out against NC.'}
        </span>
      ) : (
        <span>{MIRROR_NEVER_SYNCED}</span>
      )}
    </div>
  )
}
