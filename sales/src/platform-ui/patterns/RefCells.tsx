import { useCallback, type ReactNode } from 'react'
import { CellLinkContext, type CellRef, type OwnRecord } from '../primitives/cellLink'
import { RefLink } from './RefLink'

/** A column that names a record, by its id: the record's type, and the row's field that holds its key (default: the
 *  column's own value — an item code, a lot; an order ref is keyed by order_id). A column with another name says it
 *  itself: `meta.ref` (or readColumn's `ref`). */
export type ColumnRefs = Record<string, CellRef>

/** Every table's cells become links to the records they name (the user, 2026-11-27): the app declares once which
 *  column ids name which record type; a table needs no code, a column opts out with `meta.ref: false`. A row without
 *  the key (no order_id for an order ref) shows the text only, as does a type this person may not read. */
export function RefCellsProvider({ refs, children }: { refs: ColumnRefs; children?: ReactNode }) {
  const link = useCallback((columnId: string, row: unknown, content: ReactNode, given?: CellRef, own?: OwnRecord) => {
    const r = given ?? refs[columnId]
    if (!r || row == null || typeof row !== 'object') return null
    const key = typeof r.key === 'function' ? (r.key as (row: unknown) => unknown)(row) : (row as Record<string, unknown>)[r.key ?? columnId]
    if (key == null || key === '' || (typeof key !== 'string' && typeof key !== 'number')) return null
    if (own && own.type === r.type && String(own.key) === String(key)) return null  // the row's own record: the row opens it
    return <RefLink record={{ type: r.type, key }} className="whitespace-nowrap">{content}</RefLink>  // a reference never breaks (SMP-1030)
  }, [refs])
  return <CellLinkContext.Provider value={link}>{children}</CellLinkContext.Provider>
}
