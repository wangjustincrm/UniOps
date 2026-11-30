import { describe, expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { LocalTable } from './primitives/LocalTable'
import { EditableTable } from './primitives/EditableTable'
import { numberColumn, readColumn } from './primitives/editableColumns'
import { DataTable, type ColumnDef } from './primitives/DataTable'
import { RefCellsProvider, type ColumnRefs } from './patterns/RefCells'
import { RecordNavContext, type RecordNav } from './patterns/recordNav'

// References on every page (the user, 2026-11-27): a table's cells that name a record are links to it — in a list and in
// a record's own tables — with no code on the page. The app says once which column ids name which type.
const REFS: ColumnRefs = { item_code: { type: 'item' }, lot: { type: 'lot' }, order_ref: { type: 'order', key: 'order_id' } }
const nav = (readable: (t: string) => boolean | undefined = () => true): RecordNav => ({
  href: (r) => `/${r.type}s/${r.key}`, open: vi.fn(), isOpen: () => false, subscribe: () => () => {}, readable,
})
const wrap = (ui: ReactNode, n: RecordNav = nav()) => render(
  <QueryClientProvider client={new QueryClient()}>
    <RecordNavContext.Provider value={n}><RefCellsProvider refs={REFS}>{ui}</RefCellsProvider></RecordNavContext.Provider>
  </QueryClientProvider>)
const link = (name: string) => screen.queryByRole('link', { name })

type Line = { id: number; item_code: string | null; lot: string | null; order_id: number | null; order_ref: string; item: string; note: string }
const rows: Line[] = [
  { id: 1, item_code: 'CF0093', lot: '26D289', order_id: 42, order_ref: 'SHP-9662', item: 'CF0010', note: 'CF0093' },
  { id: 2, item_code: null, lot: null, order_id: null, order_ref: 'SHP-0000', item: 'CF0011', note: '' },
]
const cols: ColumnDef<Line, unknown>[] = [
  { accessorKey: 'item_code', header: 'Item', cell: ({ row }) => row.original.item_code ?? 'unmatched' },  // a hand-written cell: linked as it is
  { accessorKey: 'lot', header: 'Lot' },
  { accessorKey: 'order_ref', header: 'Order' },
  { accessorKey: 'item', header: 'Other item', meta: { ref: { type: 'item' } } },  // another name: the column option
  { accessorKey: 'note', header: 'Note' },
]

describe('references in tables', () => {
  it('a column named like a record key is a link to the record; a row without the key shows the text', () => {
    wrap(<LocalTable<Line> ariaLabel="Lines" columns={cols} rows={rows} rowKey={(r) => r.id} />)
    expect(link('CF0093')).toHaveAttribute('href', '/items/CF0093')
    expect(link('26D289')).toHaveAttribute('href', '/lots/26D289')
    expect(link('SHP-9662')).toHaveAttribute('href', '/orders/42')  // keyed by order_id
    expect(link('CF0010')).toHaveAttribute('href', '/items/CF0010')  // meta.ref
    expect(link('SHP-0000')).toBeNull()  // no order_id: the text only
    expect(screen.getByText('unmatched').closest('a')).toBeNull()
    expect(screen.getAllByRole('link').map((a) => a.textContent)).toEqual(['CF0093', '26D289', 'SHP-9662', 'CF0010', 'CF0011'])  // not the note
  })

  it('a column opts out with meta.ref: false; a type this person may not read is the text only', () => {
    const off = cols.map((c) => ((c as { accessorKey?: string }).accessorKey === 'lot' ? { ...c, meta: { ref: false as const } } : c))
    wrap(<LocalTable<Line> ariaLabel="Lines" columns={off} rows={rows} rowKey={(r) => r.id} />, nav((t) => t !== 'order'))
    expect(link('26D289')).toBeNull()
    expect(link('SHP-9662')).toBeNull()
    expect(link('CF0093')).not.toBeNull()
  })

  it('in a record\'s editable table: a read-only value is a link, an editor never is', () => {
    type Edit = { id: number; item_code: string; qty: number; line: { item_code: string } }
    const lines: Edit[] = [{ id: 1, item_code: 'CF0093', qty: 2, line: { item_code: 'CF0092' } }]
    wrap(<EditableTable<Edit> ariaLabel="Delivered" rows={lines} onChange={() => {}} columns={[
      readColumn('item_code', 'Item', (l) => l.item_code),
      readColumn('from_line', 'Line item', (l) => l.line.item_code, { type: 'item', key: (l) => l.line.item_code }),
      numberColumn('lot', 'Qty', { label: () => 'Qty', get: (l) => l.qty, set: () => ({}) }),
    ]} />)
    const t = screen.getByRole('table', { name: 'Delivered' })
    expect(within(t).getByRole('link', { name: 'CF0093' })).toHaveAttribute('href', '/items/CF0093')
    expect(within(t).getByRole('link', { name: 'CF0092' })).toHaveAttribute('href', '/items/CF0092')
    expect(within(t).getByRole('spinbutton', { name: 'Qty' }).closest('a')).toBeNull()
  })

  it('a list never links a row to its own record (the row opens it); other references stay links, nested tables too', () => {
    type Item = { id: number; item_code: string; lot: string }
    const items: Item[] = [{ id: 1, item_code: 'CF0093', lot: '26D289' }]
    const own = (r: Item) => ({ type: 'item', key: r.item_code })
    const nested: ColumnDef<Item, unknown>[] = [{ accessorKey: 'item_code', header: 'Inner item' }]
    const outer: ColumnDef<Item, unknown>[] = [
      { accessorKey: 'item_code', header: 'Item' }, { accessorKey: 'lot', header: 'Lot' },
      { id: 'inner', header: 'Inner', cell: () => <DataTable<Item> ariaLabel="Inner" columns={nested} rows={[{ id: 2, item_code: 'CF0010', lot: '' }]} rowKey={(r) => r.id} /> },
    ]
    wrap(<DataTable<Item> ariaLabel="Items" columns={outer} rows={items} rowKey={(r) => r.id} rowRecord={own} />)
    expect(link('CF0093')).toBeNull()                                   // the row's own item: text, the row opens it
    expect(link('26D289')).toHaveAttribute('href', '/lots/26D289')      // another record in the row: a link
    expect(link('CF0010')).toHaveAttribute('href', '/items/CF0010')     // a table inside the row: its own rule (none)
  })

  it('without the app\'s provider (a table on its own): no links', () => {
    render(<LocalTable<Line> ariaLabel="Lines" columns={cols} rows={rows} rowKey={(r) => r.id} />)
    expect(screen.queryAllByRole('link')).toEqual([])
  })
})
