import { createContext, type ReactNode } from 'react'

/** How a table cell becomes a link to a record (the user, 2026-11-27: references on every page, no page code): given
 *  the column's id, the row and what the cell shows, the link around it — or null (not a reference, no key, not
 *  readable). The app provides it once (RefCellsProvider); every DataTable (a list, a record's own table) asks it for
 *  each cell, unless the column says `meta.ref: false`. */
export type CellLinker = (columnId: string, row: unknown, content: ReactNode, ref?: CellRef<never>, own?: OwnRecord) => ReactNode | null

/** The record a row is itself (a list's own record type and key): a cell naming it is not a link — the row opens it. */
export interface OwnRecord { type: string; key: string | number }

/** The record a column names: its type, and where the row holds its key (a field; default the column's id), or how to
 *  read it from the row. */
export interface CellRef<T = never> { type: string; key?: string | ((row: T) => unknown) }

export const CellLinkContext = createContext<CellLinker | null>(null)

/** Set by each DataTable for its own rows only (a table inside a row's sheet sets its own, or none). */
export const RowRecordContext = createContext<((row: unknown) => OwnRecord | undefined) | null>(null)
