import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { DataTable, type ColumnDef } from './primitives/DataTable'

// UX round 4 M4: a list's rows are one Tab stop (a roving tabindex): arrows, Home and End move, Enter opens.
type Row = { id: number; name: string }
const rows: Row[] = [{ id: 1, name: 'Ann' }, { id: 2, name: 'Bea' }, { id: 3, name: 'Cy' }]
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'name', header: 'Name' }]
const rowOf = (name: string) => screen.getByText(name).closest('tr') as HTMLElement
const stops = () => Array.from(document.querySelectorAll('tr[data-row-id]')).filter((r) => r.getAttribute('tabindex') === '0')

describe('the rows of a list', () => {
  it('are one Tab stop; the arrows, Home and End move the focus; Enter opens the focused row', () => {
    const open = vi.fn()
    render(<DataTable<Row> ariaLabel="T" columns={columns} rows={rows} rowKey={(r) => r.id} cardsBelow={false} onRowClick={open} />)
    expect(stops()).toEqual([rowOf('Ann')])                                                 // deny: not three stops
    expect(rowOf('Bea')).toHaveAttribute('tabindex', '-1')
    rowOf('Ann').focus()
    fireEvent.keyDown(rowOf('Ann'), { key: 'ArrowDown' })
    expect(document.activeElement).toBe(rowOf('Bea'))
    expect(stops()).toEqual([rowOf('Bea')])                                                 // the stop follows the focus
    fireEvent.keyDown(rowOf('Bea'), { key: 'End' })
    expect(document.activeElement).toBe(rowOf('Cy'))
    fireEvent.keyDown(rowOf('Cy'), { key: 'Home' })
    expect(document.activeElement).toBe(rowOf('Ann'))
    fireEvent.keyDown(rowOf('Ann'), { key: 'ArrowUp' })
    expect(document.activeElement).toBe(rowOf('Ann'))                                       // stays at the top
    fireEvent.keyDown(rowOf('Ann'), { key: 'Enter' })
    expect(open).toHaveBeenCalledWith(rows[0])                                              // admit: Enter opens
  })

  it('admit: a list whose rows do not open has no row stops at all', () => {
    render(<DataTable<Row> ariaLabel="T" columns={columns} rows={rows} rowKey={(r) => r.id} cardsBelow={false} />)
    expect(rowOf('Ann')).not.toHaveAttribute('tabindex')
  })
})
