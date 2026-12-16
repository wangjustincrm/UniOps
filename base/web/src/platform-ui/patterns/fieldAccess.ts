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

/** The search box's hint: what it looks in, by the fields' labels (never a hidden field); none: the plain hint. */
export function searchHint(meta: ListMeta | undefined): string | undefined {
  const names = meta?.search_fields
  if (!names?.length) return undefined
  const label = (n: string) => meta?.fields.find((f) => f.name === n)?.label ?? n
  return `Search ${names.map(label).join(', ')}…`
}
