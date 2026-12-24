import type { MarkDef, MarkFilter } from './Mark'

/** A mark the list can find: `mark('Overdue', { field: 'days_late', op: 'gt', value: '0' })` (see Mark). */
export const mark = (label: string, filter: Omit<MarkFilter, 'label'>): MarkDef => ({ label, filter: { ...filter, label } })

/** What a shown-only mark's tip says. */
export const SHOWN_ONLY_TIP = "Shown only: this can't be searched"

/** Whether two filter values are the same choice: scalars compared as their text (a preset's True and a ticked mark's
 *  'true', a saved view's 5 and '5'), lists item by item, anything else by its JSON. */
export function sameFilterValue(a: unknown, b: unknown): boolean {
  const scalar = (v: unknown) => v === null || v === undefined || ['string', 'number', 'boolean'].includes(typeof v)
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => sameFilterValue(x, b[i]))
  if (scalar(a) && scalar(b)) return a == null || b == null ? a == null && b == null : String(a) === String(b)
  return JSON.stringify(a) === JSON.stringify(b)
}
