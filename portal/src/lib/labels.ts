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

/** "vendor_name" -> "Vendor Name", "in_review" -> "In Review", "pa_number" -> "PA Number". */
export function humanizeCode(code: string): string {
  const words = code.replace(/_/g, ' ').trim().replace(/\s+/g, ' ')
  return acronymCase(words.replace(/(^|\s)([a-z])/g, (_, sp: string, c: string) => sp + c.toUpperCase()))
}
