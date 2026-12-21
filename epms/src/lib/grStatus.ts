import type { BadgeTone } from '@uniops/shell'
import type { GrStatus } from '@/services/gr'

/**
 * GR statuses on the Goods Receipt list. A refused receipt is `rejected`
 * (crud/gr.py action "reject"); the list had no entry for it, and one such row
 * blanked the whole page (ISS-0368).
 */
const GR_STATUS_BADGES: Record<GrStatus, { label: string; variant: BadgeTone }> = {
  pending_ack:        { label: 'Pending Acknowledgement', variant: 'warning' },
  collection_pending: { label: 'Collection Pending',      variant: 'warning' },
  collected:          { label: 'Collected',               variant: 'success' },
  confirmed:          { label: 'Confirmed',               variant: 'success' },
  discrepancy:        { label: 'Discrepancy',             variant: 'danger'  },
  rejected:           { label: 'Rejected',                variant: 'danger'  },
  cancelled:          { label: 'Cancelled',               variant: 'outline' },
}

/** Never undefined: a status this page does not know yet is shown in words on
 *  a neutral badge. */
export function grStatusBadge(status: string): { label: string; variant: BadgeTone } {
  const known = (GR_STATUS_BADGES as Partial<Record<string, { label: string; variant: BadgeTone }>>)[status]
  if (known) return known
  const words = status.replace(/_/g, ' ').trim()
  return { label: words ? words[0].toUpperCase() + words.slice(1) : 'Unknown', variant: 'neutral' }
}

export const GR_STATUS_FILTERS: { value: GrStatus | 'all'; label: string }[] = [
  { value: 'all',                label: 'All' },
  { value: 'pending_ack',        label: 'Pending Ack.' },
  { value: 'collection_pending', label: 'Collection Pending' },
  { value: 'collected',          label: 'Collected' },
  { value: 'confirmed',          label: 'Confirmed' },
  { value: 'discrepancy',        label: 'Discrepancy' },
  { value: 'rejected',           label: 'Rejected' },
]
