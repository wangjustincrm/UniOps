import type { BadgeTone } from '@uniops/shell'
import type { InvoiceStatus } from '@/services/invoices'

// One table for an invoice's status label and badge tone, used by the invoice
// list, the invoice detail page and the agreement page.
//
// The invoices table is shared: finance-api writes `paid`, or `partially_paid`
// when Finance pays a PREPAYMENT payment application
// (finance-api app/crud/payment_execute.py). A status missing from a
// Record lookup used to crash the whole Invoices tab
// ("Cannot read properties of undefined (reading 'variant')"), so every read
// goes through invoiceStatusCfg(), which falls back to a neutral badge that
// shows the raw value instead of throwing.
export const INVOICE_STATUS_CFG: Record<InvoiceStatus, { label: string; variant: BadgeTone }> = {
  unmatched:      { label: 'Unmatched',      variant: 'warning' },
  matched:        { label: 'Matched',        variant: 'success' },
  exception:      { label: 'Exception',      variant: 'danger'  },
  match_review:   { label: 'Pending Review', variant: 'info'    },
  approved:       { label: 'Approved',       variant: 'success' },
  partially_paid: { label: 'Partially Paid', variant: 'info'    },
  paid:           { label: 'Paid',           variant: 'dark'    },
  cancelled:      { label: 'Cancelled',      variant: 'outline' },
}

export function invoiceStatusCfg(status: string | null | undefined): { label: string; variant: BadgeTone } {
  const known = status ? (INVOICE_STATUS_CFG as Record<string, { label: string; variant: BadgeTone }>)[status] : undefined
  return known ?? { label: status || '—', variant: 'neutral' }
}
