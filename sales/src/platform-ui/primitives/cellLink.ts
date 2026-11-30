import { createContext, type ReactNode } from 'react'

/** How a table cell becomes a link to a record (the user, 2026-11-27: references on every page, no page code): given
 *  the column's id, the row and what the cell shows, the link around it — or null (not a reference, no key, not
 *  readable). The app provides it once (RefCellsProvider); every DataTable (a list, a record's own table) asks it for
 *  each cell, unless the column says `meta.ref: false`. */
export type CellLinker = (columnId: string, row: unknown, content: ReactNode, ref?: CellRef<never>) => ReactNode | null

/** The record a column names: its type, and where the row holds its key (a field; default the column's id), or how to
 *  read it from the row. */
export interface CellRef<T = never> { type: string; key?: string | ((row: T) => unknown) }

export const CellLinkContext = createContext<CellLinker | null>(null)
