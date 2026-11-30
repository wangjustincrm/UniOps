import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { DataTable, type ColumnDef } from './DataTable'
import { CLOSE_DELAY } from './ColumnHeader'

// Column headers (the user, 2026-11-30, mockup v7, placement revised): the header cell is its name (cut, never wrapped)
// and what is on; the tools float in a strip at the column's end, over the next header — on pointing or a keyboard
// focus, never left open by a click — with one
// sort button (none → ascending → descending → none). Its right edge resizes the column where widths are kept.
type Row = { id: number; code: string; qty: number }
const rows: Row[] = [{ id: 1, code: 'CF0092', qty: 12 }, { id: 2, code: 'CF0010', qty: 2 }]
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }, { accessorKey: 'qty', header: 'EA' }]

function table(p: { sort?: { id: string; desc: boolean } | null; widths?: Record<string, number> } = {}) {
  const onSortChange = vi.fn()
  const onSortClear = vi.fn()
  const onWidthsChange = vi.fn()
  render(<DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
    sort={p.sort ?? null} onSortChange={onSortChange} onSortClear={onSortClear} widths={p.widths} onWidthsChange={onWidthsChange}
    onColumnMove={() => {}} headerAddon={(id) => <button type="button">{id} menu</button>}
    headerMarks={(id) => (id === 'qty' ? <span>searched</span> : null)} />)
  const head = (name: string) => screen.getByRole('columnheader', { name: new RegExp(`^${name}`) })
  const strip = (name: string) => head(name).querySelector<HTMLElement>('[data-column-strip]')!
  return { onSortChange, onSortClear, onWidthsChange, head, strip }
}

describe('column headers', () => {
  it('at rest: the name once and what is on; the strip closed; no tool takes room in the cell', () => {
    const { head, strip } = table()
    expect(strip('Code')).not.toHaveTextContent('Code')                          // the name stays in the cell, not in the strip
    expect(strip('Code')).toHaveClass('left-[calc(100%+6px)]')                   // at the column's end, past its resize edge
    expect(strip('Code').closest('th')).toBe(head('Code'))
    expect(strip('Code')).toHaveClass('invisible', 'absolute')
    expect(within(strip('Code')).getByRole('button', { name: 'code menu' })).toBeInTheDocument()  // the list's tools are in it
    expect(within(head('EA')).getByText('searched').closest('[data-column-strip]')).toBeNull()   // a mark is in the cell
    expect(within(head('Code')).queryByRole('img', { name: /sorted/ })).toBeNull()               // not sorted: no arrow
  })

  it('pointing opens the strip; it closes a moment after the pointer leaves; a click leaves nothing open', async () => {
    const { head, strip } = table()
    fireEvent.pointerEnter(head('Code'))
    expect(strip('Code')).toHaveClass('visible')
    fireEvent.pointerDown(within(head('Code')).getByRole('button', { name: 'Code' }))  // a click: its focus opens nothing more
    within(head('Code')).getByRole('button', { name: 'Code' }).focus()
    fireEvent.pointerLeave(head('Code'))
    expect(strip('Code')).toHaveClass('visible')                                   // not at once: the pointer can reach it
    await waitFor(() => expect(strip('Code')).toHaveClass('invisible'), { timeout: CLOSE_DELAY * 4 })
  })

  it('one sort button: none → ascending → descending → none; the sorted name shows its teal arrow', () => {
    let t = table()
    fireEvent.click(within(t.strip('Code')).getByRole('button', { name: 'Sort Code ascending' }))
    expect(t.onSortChange).toHaveBeenLastCalledWith({ id: 'code', desc: false })
    document.body.innerHTML = ''
    t = table({ sort: { id: 'code', desc: false } })
    expect(within(t.head('Code')).getByRole('img', { name: 'sorted ascending' })).toBeInTheDocument()
    fireEvent.click(within(t.strip('Code')).getByRole('button', { name: 'Sort Code descending' }))
    expect(t.onSortChange).toHaveBeenLastCalledWith({ id: 'code', desc: true })
    document.body.innerHTML = ''
    t = table({ sort: { id: 'code', desc: true } })
    fireEvent.click(within(t.strip('Code')).getByRole('button', { name: 'Clear the sort on Code' }))
    expect(t.onSortClear).toHaveBeenCalledWith('code')
    expect(within(t.head('EA')).queryByRole('button', { name: /Sort EA/ })).toBeNull()  // not sortable: no sort button
  })

  it('keyboard: a Tab onto the name opens the strip; ← → move along it to the edge; Esc closes it, the focus on the name', () => {
    const { head, strip } = table()
    const name = within(head('Code')).getByRole('button', { name: 'Code' })
    fireEvent.keyDown(document.body, { key: 'Tab' })
    act(() => name.focus())
    expect(strip('Code')).toHaveClass('visible')
    for (const el of strip('Code').querySelectorAll('button')) expect(el).toHaveAttribute('tabindex', '-1')  // one Tab stop
    fireEvent.keyDown(name, { key: 'ArrowRight' })
    expect(within(strip('Code')).getByRole('button', { name: 'Sort Code ascending' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' })
    expect(within(strip('Code')).getByRole('button', { name: 'code menu' })).toHaveFocus()
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' })
    expect(within(head('Code')).getByRole('separator', { name: 'Width of Code' })).toHaveFocus()
    fireEvent.keyDown(within(strip('Code')).getByRole('button', { name: 'code menu' }), { key: 'Escape' })
    expect(strip('Code')).toHaveClass('invisible')
    expect(name).toHaveFocus()
  })

  it('resizing: ← → on the edge (Shift: bigger steps), Enter or a double-click fits; a set width holds the cells', () => {
    const { head, onWidthsChange } = table({ widths: { code: 120 } })
    const edge = within(head('Code')).getByRole('separator', { name: 'Width of Code' })
    fireEvent.keyDown(edge, { key: 'ArrowRight' })
    expect(onWidthsChange).toHaveBeenLastCalledWith({ code: 130 })
    fireEvent.keyDown(edge, { key: 'ArrowLeft', shiftKey: true })
    expect(onWidthsChange).toHaveBeenLastCalledWith({ code: 70 })
    fireEvent.keyDown(edge, { key: 'Enter' })
    expect(onWidthsChange).toHaveBeenLastCalledWith({})                            // fits its content again
    fireEvent.doubleClick(edge)
    expect(onWidthsChange).toHaveBeenLastCalledWith({})
    expect(head('Code').querySelector('[data-column-width]')).toHaveStyle({ width: '120px' })
    expect(screen.getByText('CF0092').closest('div')).toHaveStyle({ width: '120px' })  // the column's cells hold to it
  })

  it('a table that keeps no widths has a plain divider, no resize edge', () => {
    render(<DataTable<Row> ariaLabel="Plain" columns={columns} rows={rows} rowKey={(r) => r.id} />)
    expect(screen.queryByRole('separator')).toBeNull()
    expect(screen.getByRole('columnheader', { name: 'Code' }).querySelector('[data-column-strip]')).toBeNull()  // nothing to open
  })
})
