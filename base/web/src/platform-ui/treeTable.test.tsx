import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TreeTable, type TreeColumn, type TreeTableNode } from './primitives/TreeTable'
import { treeTableRows } from './primitives/treeTableRows'
import { csvText } from './lib/csv'

// TreeTable (a roll-up report's tree with figures): a row opens to the rows under it, loaded once; a failure is a
// Retry row; a new resetKey closes everything. And its rows as CSV.

type Row = TreeTableNode & { orders: number }
const r = (id: number, name: string, child_count = 0, orders = 0): Row => ({ id, name, child_count, orders })
const ROOTS = [r(1, 'Retail', 2, 5), r(2, 'Online', 0, 1)]
const UNDER: Record<number, Row[]> = { 1: [r(10, 'Loblaws', 0, 3), r(11, 'Sobeys', 0, 2)] }
const COLS: TreeColumn<Row>[] = [{ id: 'orders', header: 'Orders', cell: (l) => String(l.node.orders), text: (l) => String(l.node.orders) }]
const open = (name: string) => screen.getByRole('button', { name: `Open ${name}` })

describe('TreeTable', () => {
  it('opens a row by loading the rows under it once; closing and opening again asks nothing more', async () => {
    const load = vi.fn(async (n: Row) => UNDER[n.id] ?? [])
    const shown = vi.fn()
    render(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} onShown={shown} />)
    expect(screen.queryByRole('button', { name: 'Open Online' })).toBeNull()  // nothing under it: no chevron
    fireEvent.click(open('Retail'))
    fireEvent.click(screen.getByRole('button', { name: 'Close Retail' }))
    fireEvent.click(open('Retail'))  // opened again while its first load is under way
    expect(await screen.findByText('Loblaws')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Close Retail' })).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Close Retail' }))
    expect(screen.queryByText('Loblaws')).toBeNull()
    fireEvent.click(open('Retail'))
    expect(screen.getByText('Sobeys')).toBeInTheDocument()
    expect(load).toHaveBeenCalledTimes(1)
    const last = shown.mock.calls.at(-1)![0] as { node: Row; level: number; parent: Row | null }[]
    expect(last.map((l) => [l.node.name, l.level, l.parent?.name ?? null])).toEqual(
      [['Retail', 1, null], ['Loblaws', 2, 'Retail'], ['Sobeys', 2, 'Retail'], ['Online', 1, null]])
    expect(treeTableRows(last, COLS, 'Group')).toEqual([['Level', 'Group', 'Orders'], ['1', 'Retail', '5'], ['2', 'Loblaws', '3'],
      ['2', 'Sobeys', '2'], ['1', 'Online', '1']])
  })

  it('a level that failed says so with Retry, and Retry loads it', async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error('down')).mockResolvedValueOnce(UNDER[1])
    render(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} />)
    fireEvent.click(open('Retail'))
    fireEvent.click(await screen.findByRole('button', { name: "Couldn't load — Retry" }))
    expect(await screen.findByText('Loblaws')).toBeInTheDocument()
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('a new resetKey closes every row and drops what was loaded (an answer for the old key is ignored)', async () => {
    let answer: (rows: Row[]) => void = () => {}
    const load = vi.fn((n: Row) => (n.id === 1 && load.mock.calls.length === 1
      ? new Promise<Row[]>((res) => { answer = res }) : Promise.resolve(UNDER[n.id] ?? [])))
    const shown = vi.fn()
    const { rerender } = render(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} resetKey="a" onShown={shown} />)
    fireEvent.click(open('Retail'))
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    const before = shown.mock.calls.length
    rerender(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} resetKey="b" onShown={shown} />)
    await act(async () => { answer([r(99, 'Stale')]) })
    expect(shown.mock.calls.length - before).toBeLessThan(3)  // told once of the closed rows, not on every render
    expect((shown.mock.calls.at(-1)![0] as unknown[]).length).toBe(2)
    expect(screen.queryByText('Stale')).toBeNull()
    expect(open('Retail')).toHaveAttribute('aria-expanded', 'false')
    // act flushes the answer AND onShown's effect before asserting (findByText saw the row before the effect ran: the
    // 12-16 flake, "expected 2 to be 4"); no polling, no timeout
    await act(async () => { fireEvent.click(open('Retail')) })
    expect(screen.getByText('Loblaws')).toBeInTheDocument()  // the admission half: loaded again for the new key
    expect(load).toHaveBeenCalledTimes(2)
    expect((shown.mock.calls.at(-1)![0] as unknown[]).length).toBe(4)
    expect(within(screen.getByRole('treegrid')).getAllByRole('row').length).toBe(5)  // the header and 4 rows
  })
})

const rowOf = (name: string) => screen.getByText(name).closest('tr')!

describe('TreeTable as a treegrid', () => {
  it('says each row\'s level, place and state, and moves with ↑ ↓ → ← Home End', async () => {
    const load = vi.fn(async (n: Row) => UNDER[n.id] ?? [])
    render(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} />)
    expect(screen.getByRole('treegrid', { name: 'Groups' })).toBeInTheDocument()
    const retail = rowOf('Retail')
    expect([retail.getAttribute('aria-level'), retail.getAttribute('aria-posinset'), retail.getAttribute('aria-setsize')]).toEqual(['1', '1', '2'])
    expect(retail).toHaveAttribute('aria-expanded', 'false')
    expect(rowOf('Online')).not.toHaveAttribute('aria-expanded')  // nothing under it
    expect(retail).toHaveAttribute('tabindex', '0')
    expect(rowOf('Online')).toHaveAttribute('tabindex', '-1')  // one row in the tab order
    retail.focus()
    fireEvent.keyDown(retail, { key: 'ArrowRight' })           // opens
    expect(await screen.findByText('Loblaws')).toBeInTheDocument()
    expect(rowOf('Retail')).toHaveAttribute('aria-expanded', 'true')
    expect(rowOf('Loblaws')).toHaveAttribute('aria-level', '2')
    fireEvent.keyDown(rowOf('Retail'), { key: 'ArrowRight' })  // open: to its first row
    expect(document.activeElement).toBe(rowOf('Loblaws'))
    fireEvent.keyDown(rowOf('Loblaws'), { key: 'ArrowDown' })
    expect(document.activeElement).toBe(rowOf('Sobeys'))
    fireEvent.keyDown(rowOf('Sobeys'), { key: 'End' })
    expect(document.activeElement).toBe(rowOf('Online'))
    fireEvent.keyDown(rowOf('Online'), { key: 'ArrowUp' })
    expect(document.activeElement).toBe(rowOf('Sobeys'))
    fireEvent.keyDown(rowOf('Sobeys'), { key: 'ArrowLeft' })   // a leaf: to the row above it
    expect(document.activeElement).toBe(rowOf('Retail'))
    fireEvent.keyDown(rowOf('Retail'), { key: 'ArrowLeft' })   // open: closes
    expect(screen.queryByText('Loblaws')).toBeNull()
    fireEvent.keyDown(rowOf('Online'), { key: 'Home' })
    expect(document.activeElement).toBe(rowOf('Retail'))
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('a new version (the roots read again) reads the open rows\' rows again, and they stay open', async () => {
    const load = vi.fn(async (n: Row) => UNDER[n.id] ?? [])
    const { rerender } = render(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} version={1} />)
    fireEvent.click(open('Retail'))
    expect(await screen.findByText('Loblaws')).toBeInTheDocument()
    rerender(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} version={1} />)
    expect(load).toHaveBeenCalledTimes(1)  // the same version: nothing read again
    load.mockResolvedValueOnce([r(10, 'Loblaws', 0, 7)])
    rerender(<TreeTable<Row> ariaLabel="Groups" roots={ROOTS} load={load} columns={COLS} version={2} />)
    await screen.findByText('7')
    expect(load).toHaveBeenCalledTimes(2)
    expect(screen.queryByText('Sobeys')).toBeNull()
    expect(rowOf('Retail')).toHaveAttribute('aria-expanded', 'true')
  })
})

describe('csvText', () => {
  it('quotes what must be, keeps a formula as text and a negative number as a number', () => {
    expect(csvText([['a,b', 'say "hi"', '=SUM(A1)', '-12.50', '@x']])).toBe('"a,b","say ""hi""",\'=SUM(A1),-12.50,\'@x\r\n')
  })
})
