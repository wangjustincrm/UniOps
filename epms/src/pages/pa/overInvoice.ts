import { withinOneCent } from '@/lib/money'

/** How much `total` is above what the invoices bill; 0 when it is not, or when
 *  there is no invoice to compare with (ISS-0374). */
export function overInvoiceAmount(total: number, invoices: { total_amount: number | string }[]): number {
  if (invoices.length === 0) return 0
  const billed = invoices.reduce((s, inv) => s + Number(inv.total_amount), 0)
  return total > billed && !withinOneCent(total, billed) ? Math.round((total - billed) * 100) / 100 : 0
}
