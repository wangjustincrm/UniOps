import type { ColumnDef, RowData } from '@tanstack/react-table'
import type { HelpId } from '../help'
import type { CellRef } from './cellLink'
import type { MarkDef } from './Mark'

// What a column says about itself, declared with the column (2026-11-10), so every table that
// shows it reads the same thing: LocalTable and QueryTable / ListPage.
declare module '@tanstack/react-table' {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  interface ColumnMeta<TData extends RowData, TValue> {
    /** Starts hidden: the eye in the header shows it (a saved view can too). */
    hidden?: boolean
    /** In the card view (a narrow table: a phone, a narrow sheet): the card's title, a badge
     *  at its top right, or left out. Unset: a "label: value" line (the first such column is
     *  the title when no column claims it); 'select': the row's selection box, before the title. */
    card?: 'title' | 'badge' | 'hide' | 'select'
    /** A column the user chose to add (a field beyond the page's own): on a card it is always a line,
     *  never folded under "N more fields" — they asked for it. */
    chosen?: boolean
    /** A help id: a ? beside the header (and the card's label) that says what the column holds. */
    help?: HelpId
    /** A cell that names a record is a link to it. Columns named like a record key (item_code, lot, order_ref…) are
     *  links with no option; this names the record for any other column, or `false`: not a link. */
    ref?: false | CellRef<TData>
    /** Where the link finds the row's fields when the table wraps its rows (EditableTable). */
    refRow?: (original: TData) => unknown
    /** A column drawn from several fields of the list (/meta): its header searches them — the column search, a field
     *  picker in it — and its chips name the field. Each must be a /meta field the list filters by. */
    fields?: string[]
    /** Such a column's sort: the one field it sorts by (none: not sortable). */
    sortBy?: string
    /** The marks its cells show that the list can find (Mark `of`): its search offers each as a choice, beside the
     *  field's own values — e.g. Status: Over shipped, Short shipped. */
    marks?: MarkDef[]
  }
}

export const columnId = <T,>(c: ColumnDef<T, unknown>): string =>
  c.id ?? (c as { accessorKey?: string }).accessorKey ?? ''

/** The column, starting hidden: `startHidden(col.text('sscc', 'SSCC'))`. */
export const startHidden = <T,>(c: ColumnDef<T, unknown>): ColumnDef<T, unknown> => ({ ...c, meta: { ...c.meta, hidden: true } })

/** The ids that start hidden: the columns that say so, and `extra` (a page's choice that depends on its data). */
export const startsHidden = <T,>(columns: ColumnDef<T, unknown>[], extra: readonly string[] = []): string[] =>
  [...new Set([...columns.filter((c) => c.meta?.hidden).map(columnId), ...extra])]

/** The column, in the card view as `card` (title / badge / hide): `onCard(col.text('ref', 'Ref'), 'title')`. */
export const onCard = <T,>(c: ColumnDef<T, unknown>, card: 'title' | 'badge' | 'hide'): ColumnDef<T, unknown> => ({ ...c, meta: { ...c.meta, card } })

/** The column, with a ? beside its header saying what it holds: `withHelp(col.number('on_hand_ea', 'On hand'), 'term:On hand')`. */
export const withHelp = <T,>(c: ColumnDef<T, unknown>, help: HelpId): ColumnDef<T, unknown> => ({ ...c, meta: { ...c.meta, help } })
