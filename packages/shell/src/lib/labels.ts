// Stored codes and ids as words for the screen (ISS-0307, ISS-0452). One copy
// for every module: Portal's humanizeCode moved here, and the status badge,
// labelOf and docRef use it, so a code that has no label yet reads as words
// ("pending_ack" -> "Pending Ack"), never as the raw key or an id.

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
export function humanizeCode(code: string | null | undefined): string {
  const words = String(code ?? '').replace(/_/g, ' ').trim().replace(/\s+/g, ' ')
  return acronymCase(words.replace(/(^|\s)([a-z])/g, (_, sp: string, c: string) => sp + c.toUpperCase()))
}

const isDev = (): boolean => {
  try {
    return (import.meta as { env?: { DEV?: boolean } }).env?.DEV === true
  } catch {
    return false
  }
}

const warned = new Set<string>()

/** One console warning per missing key, in development only (a missing label
 *  is a code gap, not something to show the user). */
export function warnMissingLabel(what: string, key: string): void {
  if (!isDev()) return
  const id = `${what}\u0000${key}`
  if (warned.has(id)) return
  warned.add(id)
  console.warn(`[uniops] no ${what} for "${key}": shown as "${humanizeCode(key)}". Add it to the label table.`)
}

/**
 * The label of `key` in a label table, or the key as words when the table has
 * no entry (warned once in development). Use it instead of `MAP[key] ?? key`,
 * which printed the raw code ("series_fully_started", "nc_milk") to the user.
 */
export function labelOf(map: Readonly<Partial<Record<string, string>>>, key: string | null | undefined, what = 'label'): string {
  if (key == null || key === '') return ''
  const hit = Object.prototype.hasOwnProperty.call(map, key) ? (map as Record<string, string | undefined>)[key] : undefined
  if (hit != null) return hit
  warnMissingLabel(what, key)
  return humanizeCode(key)
}

/**
 * A document reference on screen: its number, or "(no number)" — never the
 * first characters of its id (UI-USER-001: no raw UUID; ISS-0452). Use it
 * instead of `number ?? id.slice(0, 8)`.
 */
export function docRef(number: string | null | undefined, kind?: string): string {
  const n = typeof number === 'string' ? number.trim() : ''
  if (n) return n
  return kind ? `${kind} (no number)` : '(no number)'
}
