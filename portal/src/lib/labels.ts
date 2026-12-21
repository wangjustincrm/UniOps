import { roleLabel } from '@uniops/shell'

/**
 * Turning stored codes into words for the screen (ISS-0307). Display only: the
 * codes themselves (field names, status values, permission_defs labels) are
 * data and stay as they are.
 */

// Short forms that are written in capitals wherever they appear as a word.
const ACRONYMS = new Set([
  'ap', 'ar', 'bom', 'bp', 'coa', 'erp', 'gl', 'gr', 'id', 'jv', 'mfa', 'mrp',
  'nc', 'oa', 'pa', 'po', 'pr', 'uom', 'vms', 'wms',
])

/** "View Pr" -> "View PR", "Pa Override Receipt" -> "PA Override Receipt". */
export function acronymCase(label: string): string {
  return label.replace(/[A-Za-z]+/g, (w) => (ACRONYMS.has(w.toLowerCase()) ? w.toUpperCase() : w))
}

/** The name of a Data Maintenance field: its own label when the schema gives one, else the field name as words. */
export function fieldLabel(f: { name: string; label?: string | null }): string {
  return f.label && f.label !== f.name && f.label !== f.name.replace(/_/g, ' ') ? f.label : humanizeCode(f.name)
}

/** "vendor_name" -> "Vendor Name", "in_review" -> "In Review", "pa_number" -> "PA Number". */
export function humanizeCode(code: string): string {
  const words = code.replace(/_/g, ' ').trim().replace(/\s+/g, ' ')
  return acronymCase(words.replace(/(^|\s)([a-z])/g, (_, sp: string, c: string) => sp + c.toUpperCase()))
}

// ── Data Maintenance code columns (ISS-0307, 30/11) ─────────────────────────
// The words each module itself shows for these codes; display only.

/** VMS visit status — VMS.md §"Status values" (On-Site, Departed), as VMS's own badge. */
const VISIT_STATUS: Record<string, string> = {
  pending_approval: 'Pending Approval', confirmed: 'Confirmed', checked_in: 'On-Site',
  checked_out: 'Departed', cancelled: 'Cancelled', no_show: 'No Show',
}
/** VMS.md VMS-PR-004. */
const VISIT_PURPOSE: Record<string, string> = {
  meeting: 'Business Meeting', maintenance: 'Equipment Maintenance', tour: 'Factory Tour',
  audit: 'Audit / Inspection', interview: 'Interview', delivery: 'Delivery', other: 'Other',
}
/** As VMS → New Visit offers them (vms VisitCreatePage). */
const VISITOR_TYPE: Record<string, string> = {
  supplier: 'Supplier', contractor: 'Contractor', inspector: 'Regulatory Inspector',
  auditor: 'Third-party Auditor', customer: 'Customer / Partner', interviewee: 'Job Candidate', other: 'Other',
}
/** OA.md §1.1 Document Types; custom forms are CFM_<CODE>. */
const CLAIM_TYPE: Record<string, string> = {
  EXP: 'General Expense', MIL: 'Mileage Claim', TRA: 'Travel Application', TRV: 'Travel Expense',
}
const PAYMENT_METHOD: Record<string, string> = {
  bank_transfer: 'Bank Transfer', eft: 'EFT', cheque: 'Cheque', wire: 'Wire',
  credit_card: 'Credit Card', other: 'Other',
}
/** Task Inbox document_type: "agr" is an agreement; the others read as words / acronyms. */
const DOCUMENT_TYPE: Record<string, string> = { agr: 'Agreement' }

// Columns holding a stored code ("in_review", "confirm_receipt", "po").
const CODE_COLUMNS = new Set(['status', 'type', 'document_type', 'agreement_type', 'receipt_type'])
const LOWER_CODE = /^[a-z][a-z0-9_]*$/

/**
 * A Data Maintenance cell value as words: "checked_in" → "On-Site",
 * "confirm_receipt" → "Confirm Receipt", "po" → "PO", "requester" →
 * "Requester", false → "No". Values that are not a known code are returned
 * as they are (free text, numbers, ids). `entity` is "<system>:<entity key>".
 */
export function codeLabel(column: string, value: unknown, entity = ''): string | null {
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value !== 'string' || value === '') return null
  const pick = (map: Record<string, string>) => map[value] ?? (LOWER_CODE.test(value) ? humanizeCode(value) : value)
  switch (column) {
    case 'assigned_role': return roleLabel(value)
    case 'visit_purpose': return pick(VISIT_PURPOSE)
    case 'visitor_type': return pick(VISITOR_TYPE)
    case 'payment_method': return pick(PAYMENT_METHOD)
    case 'claim_type': {
      if (CLAIM_TYPE[value]) return CLAIM_TYPE[value]
      const cfm = /^CFM_(.+)$/.exec(value)
      return cfm ? `Custom Form (${cfm[1]})` : value
    }
    case 'document_type': return pick(DOCUMENT_TYPE)
    case 'status': if (entity === 'vms:visit') return pick(VISIT_STATUS); break
  }
  if (CODE_COLUMNS.has(column) && LOWER_CODE.test(value)) return humanizeCode(value)
  return null
}
