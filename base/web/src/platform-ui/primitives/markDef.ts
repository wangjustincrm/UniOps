import { createContext } from 'react'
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

/** Whether a list filter is this mark's own (its field, operator and value). */
export const isMarkFilter = (x: { field: string; op: string; value: unknown }, def: MarkDef): boolean =>
  x.field === def.filter.field && x.op === def.filter.op && sameFilterValue(x.value, def.filter.value)

/** What of /meta decides a mark (structural: primitives do not import resource). */
export interface MarkMeta {
  fields: { name: string; filterable: boolean }[]
  field_access?: Record<string, { level: string }>
  sensitive?: { path: string }[]
}

/** Whether THIS person can search by the mark: its field is in /meta, filterable, neither hidden nor masked for them
 *  (field_access) and not a sensitive value. Not usable: no choice in its column's search, its cell draws it as shown
 *  only, and its filter is never sent (a view's is dropped on opening). No /meta yet: not usable. */
export function markUsable(def: MarkDef, meta: MarkMeta | undefined): boolean {
  const name = def.filter.field
  const level = meta?.field_access?.[name]?.level
  return !!meta && meta.fields.some((f) => f.name === name && f.filterable) && level !== 'hidden' && level !== 'masked'
    && !(meta.sensitive ?? []).some((s) => s.path === name || s.path.startsWith(`${name}.`))
}

/** The list's answer to markUsable, for the cells it renders (QueryTable provides it; outside a list every mark stays
 *  as declared). */
export const MarkUsableContext = createContext<(def: MarkDef) => boolean>(() => true)
