import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { DataTable, type ColumnDef } from './DataTable'

// Quiet headers (the user, 2026-11-30): at rest a header is its title and what is on (its sort arrow, a search mark);
// its tools — the grip, sort ↑ ↓, the help, the menu — show when it is pointed at or focused, over its right side, so
// they take no width; on a touch screen they show in line. Faded, never removed: a Tab still reaches them.
type Row = { id: number; code: string; qty: number }
const rows: Row[] = [{ id: 1, code: 'CF0092', qty: 12 }, { id: 2, code: 'CF0010', qty: 2 }]
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }, { accessorKey: 'qty', header: 'EA' }]
const QUIET = ['opacity-0', 'group-hover/th:opacity-100', 'group-focus-within/th:opacity-100', 'pointer-coarse:opacity-100', 'pointer-coarse:static']

function table(sort: { id: string; desc: boolean } | null, onSortChange = vi.fn()) {
  render(<DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
    sort={sort} onSortChange={onSortChange} onColumnMove={() => {}}
    headerAddon={(id) => <button type="button">{id} menu</button>} headerMarks={(id) => (id === 'qty' ? <span>searched</span> : null)} />)
  return { onSortChange, head: (name: string) => screen.getByRole('columnheader', { name: new RegExp(name) }) }
}

describe('quiet headers', () => {
  it('at rest: the title and what is on; the tools faint together, over the right side', () => {
    const { head } = table(null)
    const code = head('Code')
    const tools = code.querySelector<HTMLElement>('[data-column-tools]')!
    for (const c of QUIET) expect(tools).toHaveClass(c)
    expect(tools).toHaveClass('absolute')
    expect(within(tools).getByRole('button', { name: 'code menu' })).toBeInTheDocument()       // the addon is a tool
    expect(code.querySelector('[data-column-grip]')).toHaveClass('opacity-0', 'absolute')     // the grip too
    expect(within(head('EA')).getByText('searched').closest('[data-column-tools]')).toBeNull()  // a mark is not
    expect(within(code).getByRole('button', { name: 'Code' }).querySelector('svg')).toBeNull()   // not sorted: no arrow at rest
  })

  it('sort ↑ ↓ are tools; the one in use is pressed, and the title shows its arrow', () => {
    const { head, onSortChange } = table({ id: 'code', desc: true })
    const code = head('Code')
    expect(within(code).getByRole('button', { name: 'Sort Code descending' })).toHaveAttribute('aria-pressed', 'true')
    expect(within(code).getByRole('button', { name: 'Sort Code ascending' })).toHaveAttribute('aria-pressed', 'false')
    expect(within(code).getByRole('button', { name: 'Code' }).querySelector('svg')).not.toBeNull()  // sorted: its arrow
    fireEvent.click(within(code).getByRole('button', { name: 'Sort Code ascending' }))
    expect(onSortChange).toHaveBeenLastCalledWith({ id: 'code', desc: false })
    expect(within(head('EA')).queryByRole('button', { name: /Sort EA/ })).toBeNull()             // not sortable: none
  })
})
