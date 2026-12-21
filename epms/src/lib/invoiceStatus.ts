import type { BadgeTone } from '@uniops/shell'
import type { InvoiceStatus } from '@/services/invoices'

/** Label and colour of every invoice status (EPMS.md INV-009), for the invoice
 *  list, the invoice page and the agreement page. partially_paid is set when a
 *  prepayment PA carrying the invoice is paid, and by the NC payment sync. The
 *  list learned it in ISS-0313; the invoice page kept its own copy and failed
 *  to open (ISS-0383), so there is one copy now. */
export const INVOICE_STATUS_CFG: Record<InvoiceStatus, { label: string; variant: BadgeTone }> = {
  unmatched:      { label: 'Unmatched',      variant: 'warning' },
  matched:        { label: 'Matched',        variant: 'success' },
  exception:      { label: 'Exception',      variant: 'danger' },
  match_review:   { label: 'Pending Review', variant: 'info' },
  approved:       { label: 'Approved',       variant: 'success' },
  partially_paid: { label: 'Partially Paid', variant: 'warning' },
  paid:           { label: 'Paid',           variant: 'dark' },
  cancelled:      { label: 'Cancelled',      variant: 'outline' },
}

/** An unknown or missing status shows its own words, or a dash, instead of
 *  breaking the page. */
export function invoiceStatusCfg(status: string | null | undefined): { label: string; variant: BadgeTone } {
  if (!status) return { label: '—', variant: 'neutral' }
  return (INVOICE_STATUS_CFG as Record<string, { label: string; variant: BadgeTone }>)[status]
    ?? { label: status.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase()), variant: 'neutral' }
}
