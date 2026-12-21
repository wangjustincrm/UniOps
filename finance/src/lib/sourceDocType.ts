// Display names for a journal voucher's source_doc_type (ISS-0307: the list
// showed the stored code "nc_voucher"). Display only — the stored value, the
// API filter (?source_doc_type=) and the CSV keep the code.
// Codes: nc_sync.py ("nc_voucher"), journal_voucher.py _SUMMARY (posting
// events), gl.py (opening / close), payment_batch doc_kind.
const SOURCE_DOC_TYPE_LABEL: Record<string, string> = {
  nc_voucher: 'NC voucher',
  ap_invoice: 'AP invoice',
  ar_invoice: 'AR invoice',
  ar_receipt: 'AR receipt',
  pa: 'PA',
  pa_dir: 'Direct PA',
  expense_claim: 'Expense claim',
  exp: 'General expense (EXP)',
  mil: 'Mileage claim (MIL)',
  trv: 'Travel expense (TRV)',
  cfm: 'Custom form (CFM)',
  gl_opening: 'Opening balance',
  gl_close: 'Year-end close',
}

/** "nc_voucher" → "NC voucher". An unknown code is shown with its underscores
 *  turned into spaces and a capital first letter, never as the raw code. */
export function sourceDocTypeLabel(code: string | null | undefined): string {
  if (!code) return '—'
  const known = SOURCE_DOC_TYPE_LABEL[code]
  if (known) return known
  const words = code.replace(/_/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : code
}
