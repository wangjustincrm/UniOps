/** Pre-tax and Tax that Edit PA fills in once the invoice or PO-line
 *  selection has changed (PRD §3.15.2 charge breakdown, same as New PA):
 *  pre-tax from the PA's derived lines or the ticked invoices, else from the
 *  ticked PO lines; tax from the invoices, else pre-tax × the PO's rate (CAD
 *  only). Nothing ticked → both empty, so the total reads "—" (ISS-0261).
 *  `tax` is what to show when the user has not typed Tax by hand. */
export function paEditAutoAmounts(i: {
  invoiceCount: number
  derivedTotal: number | null
  invoiceSubtotal: number
  invoiceTax: number
  poLinesSubtotal: number
  isAgreementMode: boolean
  currency: string | null | undefined
  taxRate: number
}): { subtotal: string; tax: string } {
  const linked = i.invoiceCount > 0
  const auto = linked ? (i.derivedTotal ?? i.invoiceSubtotal) : (i.isAgreementMode ? 0 : i.poLinesSubtotal)
  const pretax = auto > 0 ? Number(auto.toFixed(2)) : 0
  const subtotal = pretax > 0 ? String(pretax) : ''
  if (linked) return { subtotal, tax: i.invoiceTax.toFixed(2) }
  if (!i.isAgreementMode && i.currency === 'CAD' && pretax > 0) {
    return { subtotal, tax: (pretax * i.taxRate).toFixed(2) }
  }
  return { subtotal, tax: '' }
}

/** What stays selected on Edit PA after one PO is taken off, and what the
 *  amounts follow from then on (ISS-0374: they were left at the old total).
 *
 *  Lines and receipts go with their PO. An invoice belongs to a PO by header
 *  link OR by line allocation (one invoice can be split across POs), so one
 *  header-linked to the removed PO but allocated to one that stays survives.
 *  The backend rejects the stragglers this cannot see
 *  (epms-api pa.py::_assert_invoices_belong_to_pos). */
export function afterPoRemoved(i: {
  remainingPoIds: string[]
  removedLineIds: string[]
  removedGrIds: string[]
  invoices: { id: string; po_id?: string | null; allocations?: { po_id: string }[] | null }[]
  selectedInvoiceIds: Set<string>
  selectedLineIds: Set<string>
  selectedGrIds: Set<string>
}): {
  invoiceIds: Set<string>
  lineIds: Set<string>
  grIds: Set<string>
  /** 'invoices' when the PA had invoices ticked, else the PO lines decide. */
  amountsFollow: 'invoices' | 'lines'
} {
  const without = (set: Set<string>, gone: string[]) => new Set([...set].filter((id) => !gone.includes(id)))
  const uncovered = i.invoices
    .filter((inv) => !(
      (inv.po_id != null && i.remainingPoIds.includes(inv.po_id))
      || (inv.allocations ?? []).some((a) => i.remainingPoIds.includes(a.po_id))))
    .map((inv) => inv.id)
  return {
    invoiceIds: without(i.selectedInvoiceIds, uncovered),
    lineIds: without(i.selectedLineIds, i.removedLineIds),
    grIds: without(i.selectedGrIds, i.removedGrIds),
    amountsFollow: i.selectedInvoiceIds.size > 0 ? 'invoices' : 'lines',
  }
}
