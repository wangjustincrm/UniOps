import type { ColumnDef } from '../primitives/DataTable'
import { columnId } from '../primitives/columnMeta'
import type { FieldSpec } from './SchemaForm'
import type { FieldLevel, ListMeta } from '../resource/listMeta'

/** Field access (P1.4) on the page: the levels the server gives this person (`/meta` field_access, a record's
 *  `/allowed` fields). Hidden: left out — no column, no form field, no label. Read-only and masked: shown, never an
 *  input, with the reason (it names the role). Nothing given: everything as before. */
export type FieldLevels = Record<string, FieldLevel> | undefined

export function hiddenFields(levels: FieldLevels): Set<string> {
  return new Set(Object.entries(levels ?? {}).filter(([, l]) => l.level === 'hidden').map(([n]) => n))
}

/** A form's fields for this person: hidden ones left out, read-only and masked ones read-only with why. A form that
 *  is read-only as a whole (no write key, a row they may not edit) only leaves out the hidden: its own reason says it. */
export function withFieldLevels(fields: FieldSpec[], levels: FieldLevels, writable = true): FieldSpec[] {
  if (!levels) return fields
  return fields.flatMap((f) => {
    const l = levels[f.name]
    if (!l) return [f]
    if (l.level === 'hidden') return []
    return writable ? [{ ...f, readOnly: true, readOnlyReason: l.reason ?? undefined }] : [f]
  })
}

/** A list's columns for this person: a column showing a hidden field is not there at all (nor in the chooser). */
export function withoutHiddenColumns<T>(columns: ColumnDef<T, unknown>[], meta: ListMeta | undefined): ColumnDef<T, unknown>[] {
  const gone = hiddenFields(meta?.field_access)
  return gone.size ? columns.filter((c) => !gone.has(columnId(c))) : columns
}

const labelIn = (meta: ListMeta | undefined) => (n: string) => meta?.fields.find((f) => f.name === n)?.label ?? n
const orList = (xs: string[]) => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} or ${xs.at(-1)}`)

/** What the search looks in, in words (UX round 4 H1): "Name, Company or Email (whole value)" — by the fields'
 *  labels, never a hidden field; undefined when the list does not say. */
export function searchWords(meta: ListMeta | undefined): string | undefined {
  const names = meta?.search_fields
  if (!names?.length) return undefined
  const label = labelIn(meta)
  const whole = new Set(meta?.search_whole ?? [])
  return orList(names.map((n) => (whole.has(n) ? `${label(n)} (whole value)` : label(n))))
}

/** The search box's hint: what it looks in (none: the plain hint). */
export function searchHint(meta: ListMeta | undefined): string | undefined {
  const words = searchWords(meta)
  return words ? `Search ${words}…` : undefined
}

/** The fields one can see that the search does not look in (UX round 4 H1): named when a search finds nothing. */
export function notSearched(meta: ListMeta | undefined): string | undefined {
  if (!meta?.search_fields?.length) return undefined
  const searched = new Set(meta.search_fields)
  const rest = meta.fields.filter((f) => f.in_row !== false && f.filterable && !searched.has(f.name)).map((f) => f.label)
  return rest.length ? orList(rest) : undefined
}
