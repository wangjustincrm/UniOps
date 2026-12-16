import { AlertTriangle } from 'lucide-react'
import { formatAmount } from '@/lib/utils'
import { overInvoiceAmount } from './overInvoice'

// ISS-0374 (Cassie, 10/12/2026): a PA that pays more than its invoices bill is
// pointed out to whoever raises or approves it. A warning only: freight or
// another charge may be added on purpose, so nothing is refused.

export function OverInvoiceNotice({ total, invoices, currency }: {
  /** Pre-tax + tax + freight + other charges, before any prepayment is deducted. */
  total: number
  invoices: { total_amount: number | string }[]
  currency: string
}) {
  const over = overInvoiceAmount(total, invoices)
  if (over === 0) return null
  const billed = invoices.reduce((s, inv) => s + Number(inv.total_amount), 0)
  return (
    <div role="status" className="flex items-start gap-2 rounded-lg border border-warning-line bg-warning-soft px-3 py-2">
      <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0 text-warning-fg" />
      <p className="text-xs text-warning-fg">
        The total {formatAmount(total, currency)} is {formatAmount(over, currency)} more than the linked{' '}
        {invoices.length === 1 ? 'invoice' : 'invoices'} ({formatAmount(billed, currency)}). Check the amounts before paying.
      </p>
    </div>
  )
}
