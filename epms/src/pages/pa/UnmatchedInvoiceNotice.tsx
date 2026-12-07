import { AlertTriangle } from 'lucide-react'

// ISS-0174 (Cassie, 07/12/2026): an invoice that is not matched — still
// Unmatched, or in Exception (e.g. AP asked the vendor for a credit note) — may
// go on a PO-route PA, but the person raising it is warned first. A warning
// only: nothing is refused, the PA can still be saved and submitted.
const NOT_MATCHED = ['unmatched', 'exception']

export function notMatchedInvoices<T extends { status: string }>(invoices: T[]): T[] {
  return invoices.filter((inv) => NOT_MATCHED.includes(inv.status))
}

export function UnmatchedInvoiceNotice({ invoices }: { invoices: { internal_ref: string; status: string }[] }) {
  const open = notMatchedInvoices(invoices)
  if (open.length === 0) return null
  const named = open.map((inv) => `${inv.internal_ref} (${inv.status === 'exception' ? 'Exception' : 'Unmatched'})`).join(', ')
  return (
    <div role="status" className="flex items-start gap-2 rounded-lg border border-warning-line bg-warning-soft px-3 py-2">
      <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0 text-warning-fg" />
      <p className="text-xs text-warning-fg">
        {open.length === 1 ? 'This invoice is' : 'These invoices are'} not matched yet: {named}.
        {' '}An Exception invoice may be waiting for a vendor credit note. Check with AP before paying{' '}
        {open.length === 1 ? 'it' : 'them'}.
      </p>
    </div>
  )
}
