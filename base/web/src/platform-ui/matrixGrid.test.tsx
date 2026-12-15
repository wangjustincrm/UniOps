import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ChangeBar, ChipPopover, MatrixGrid, NoticeScope, PermissionProvider, SidePanel, rollUp, type MatrixCell, type MatrixRow } from './index'
import { move, rectangle, visibleRows } from './primitives/matrixModel'

// The role-management building blocks (docs/design/role-management-ux.md, option C): MatrixGrid (an ARIA grid of a
// tree of rows × columns), ChipPopover, ChangeBar, SidePanel. Domain-free: a garden's beds × chores.

const ROWS: MatrixRow[] = [
  { id: 'veg', label: 'Vegetables', children: [
    { id: 'beans', label: 'Beans' },
    { id: 'kale', label: 'Kale' },
    { id: 'kale-note', label: 'Kale seedlings', line: true, note: 'follows Kale' },
  ] },
  { id: 'herbs', label: 'Herbs', children: [{ id: 'mint', label: 'Mint' }] },
]
const COLS = [{ id: 'water', label: 'Water' }, { id: 'weed', label: 'Weed' }, { id: 'pick', label: 'Pick' }]

function Garden({ onToggle = vi.fn(), onOpen = vi.fn(), withSelection = true }: {
  onToggle?: (c: MatrixCell) => void; onOpen?: (c: MatrixCell) => void; withSelection?: boolean
}) {
  const [sel, setSel] = useState<MatrixCell[]>([])
  return (
    <>
      <MatrixGrid ariaLabel="Chores" rowHeader="Bed" rows={ROWS} columns={COLS} layout="table"
        renderCell={({ row, column }) => `${row.id}:${column.id}`}
        cellLabel={(row, column) => `${row.label}, ${column.label}`}
        onToggle={onToggle} onOpen={onOpen}
        selection={withSelection ? sel : undefined} onSelectionChange={withSelection ? setSel : undefined} />
      <output data-testid="sel">{sel.map((c) => `${c.row}:${c.col}`).join(' ')}</output>
    </>
  )
}

const cell = (name: string) => screen.getByRole('gridcell', { name })
const key = (el: Element, k: string, init: object = {}) => fireEvent.keyDown(el, { key: k, ...init })

describe('matrixModel', () => {
  const vis = visibleRows(ROWS, new Set(['veg', 'herbs']))
  it('lists the rows of expanded groups only', () => {
    expect(vis.map((v) => v.row.id)).toEqual(['veg', 'beans', 'kale', 'kale-note', 'herbs', 'mint'])
    expect(visibleRows(ROWS, new Set(['herbs'])).map((v) => v.row.id)).toEqual(['veg', 'herbs', 'mint'])
  })
  it('moves within the edges, keeps a line row on its header, and pages by top-level rows', () => {
    expect(move({ r: 0, c: 0 }, 'ArrowUp', vis, 3)).toEqual({ r: 0, c: 0 })
    expect(move({ r: 1, c: 3 }, 'ArrowRight', vis, 3)).toEqual({ r: 1, c: 3 })
    expect(move({ r: 2, c: 2 }, 'ArrowDown', vis, 3)).toEqual({ r: 3, c: 0 })  // the line row has no cells
    expect(move({ r: 1, c: 1 }, 'End', vis, 3)).toEqual({ r: 1, c: 3 })
    expect(move({ r: 1, c: 2 }, 'PageDown', vis, 3)).toEqual({ r: 4, c: 2 })
    expect(move({ r: 5, c: 2 }, 'PageUp', vis, 3)).toEqual({ r: 4, c: 2 })
  })
  it('selects a rectangle without row headers or line rows', () => {
    expect(rectangle({ r: 1, c: 0 }, { r: 3, c: 2 }, vis, COLS).map((c) => `${c.row}:${c.col}`))
      .toEqual(['beans:water', 'beans:weed', 'kale:water', 'kale:weed'])
  })
  it('rolls a column up: all, none, some', () => {
    expect(rollUp([true, true])).toBe(true)
    expect(rollUp([false, false])).toBe(false)
    expect(rollUp([true, false])).toBe('mixed')
    expect(rollUp([])).toBe(false)
  })
})

describe('MatrixGrid', () => {
  it('is an ARIA grid with one tab stop, levels and expanded states', () => {
    render(<Garden />)
    const grid = screen.getByRole('grid', { name: 'Chores' })
    expect(grid).toHaveAttribute('aria-multiselectable', 'true')
    const stops = [...grid.querySelectorAll('[tabindex="0"]')]
    expect(stops).toHaveLength(1)
    expect(stops[0]).toHaveTextContent('Vegetables')
    const veg = screen.getAllByRole('row').find((r) => r.textContent?.startsWith('Vegetables'))!
    expect(veg).toHaveAttribute('aria-level', '1')
    expect(veg).toHaveAttribute('aria-expanded', 'true')
    expect(cell('Beans, Water').closest('tr')).toHaveAttribute('aria-level', '2')
  })

  it('moves the focus with the arrows, collapses with ← and expands with →, Space and Enter are the caller’s', () => {
    const onToggle = vi.fn()
    const onOpen = vi.fn()
    render(<Garden onToggle={onToggle} onOpen={onOpen} />)
    const veg = screen.getByRole('rowheader', { name: /Vegetables/ })
    act(() => veg.focus())
    key(veg, 'ArrowDown')
    const beans = screen.getByRole('rowheader', { name: /Beans/ })
    expect(beans).toHaveFocus()
    key(beans, 'ArrowRight')
    expect(cell('Beans, Water')).toHaveFocus()
    expect(cell('Beans, Water')).toHaveAttribute('tabindex', '0')
    expect(beans).toHaveAttribute('tabindex', '-1')
    key(cell('Beans, Water'), ' ')
    expect(onToggle).toHaveBeenCalledWith({ row: 'beans', col: 'water' })
    key(cell('Beans, Water'), 'Enter')
    expect(onOpen).toHaveBeenCalledWith({ row: 'beans', col: 'water' })
    key(cell('Beans, Water'), 'Home')
    expect(beans).toHaveFocus()
    key(beans, 'ArrowLeft')  // to its group
    expect(veg).toHaveFocus()
    key(veg, 'ArrowLeft')  // collapse
    expect(screen.queryByRole('rowheader', { name: /Beans/ })).toBeNull()
    expect(onToggle).toHaveBeenCalledTimes(1)
    key(veg, 'ArrowRight')  // expand
    expect(screen.getByRole('rowheader', { name: /Beans/ })).toBeInTheDocument()
  })

  it('selects a rectangle with Shift + arrows and Shift + click, adds with Ctrl + click, clears with Escape', () => {
    render(<Garden />)
    const water = cell('Beans, Water')
    fireEvent.mouseDown(water)
    act(() => water.focus())
    key(water, 'ArrowRight', { shiftKey: true })
    key(cell('Beans, Weed'), 'ArrowDown', { shiftKey: true })
    expect(screen.getByTestId('sel')).toHaveTextContent('beans:water beans:weed kale:water kale:weed')
    expect(cell('Kale, Weed')).toHaveAttribute('aria-selected', 'true')
    key(cell('Kale, Weed'), 'Escape')
    expect(screen.getByTestId('sel')).toHaveTextContent('')
    fireEvent.mouseDown(cell('Beans, Water'))
    fireEvent.mouseDown(cell('Mint, Pick'), { shiftKey: true })
    expect(screen.getByTestId('sel').textContent!.split(' ')).toHaveLength(12)  // beans, kale, herbs (a group row has cells), mint × 3; the line row has none
    fireEvent.mouseDown(cell('Beans, Water'))  // a plain click: no selection
    expect(screen.getByTestId('sel')).toHaveTextContent('')
    fireEvent.mouseDown(cell('Mint, Pick'), { ctrlKey: true })
    fireEvent.mouseDown(cell('Beans, Pick'), { ctrlKey: true })
    expect(screen.getByTestId('sel')).toHaveTextContent('mint:pick beans:pick')
  })

  it('without a selection handler, Shift + arrows only move', () => {
    render(<Garden withSelection={false} />)
    expect(screen.getByRole('grid')).not.toHaveAttribute('aria-multiselectable')
    const water = cell('Beans, Water')
    act(() => water.focus())
    fireEvent.mouseDown(water)
    key(water, 'ArrowRight', { shiftKey: true })
    expect(cell('Beans, Weed')).toHaveFocus()
    expect(cell('Beans, Weed')).not.toHaveAttribute('aria-selected')
  })

  it('narrow, it is a list of cards, each cell labelled by its column', () => {
    render(<MatrixGrid ariaLabel="Chores" rowHeader="Bed" rows={ROWS} columns={COLS} layout="cards"
      renderCell={({ row, column, compact }) => `${row.id}:${column.id}:${compact}`} cellLabel={(r, c) => `${r.label}, ${c.label}`} />)
    expect(screen.queryByRole('grid')).toBeNull()
    const list = screen.getByRole('list', { name: 'Chores' })
    expect(within(list).getByText('beans:water:true')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Vegetables: collapse' }))
    expect(within(list).queryByText('beans:water:true')).toBeNull()
  })
})

describe('ChipPopover', () => {
  function Chip({ locked = null as string | null, onChoose = vi.fn(), onMore = vi.fn() }) {
    const [open, setOpen] = useState(false)
    return (
      <ChipPopover label="Water: daily" open={open} onOpenChange={setOpen} value="daily" onChoose={onChoose} lockedReason={locked}
        choices={[{ value: 'daily', label: 'Daily' }, { value: 'weekly', label: 'Weekly', hint: 'on Sundays' }]}
        more={{ label: 'A schedule…', onSelect: onMore }}>Daily</ChipPopover>
    )
  }
  it('offers its choices, ticks the current one, and has a way to more', async () => {
    const onChoose = vi.fn()
    const onMore = vi.fn()
    render(<Chip onChoose={onChoose} onMore={onMore} />)
    fireEvent.click(screen.getByRole('button', { name: 'Water: daily' }))
    expect(await screen.findByRole('menuitemradio', { name: /Daily/ })).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('menuitemradio', { name: /Weekly/ }))
    expect(onChoose).toHaveBeenCalledWith('weekly')
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Water: daily' }))
    fireEvent.click(await screen.findByRole('menuitem', { name: 'A schedule…' }))
    expect(onMore).toHaveBeenCalled()
  })
  it('locked, it opens to its reason and offers nothing', async () => {
    const onChoose = vi.fn()
    render(<Chip locked="Only the gardener changes this." onChoose={onChoose} />)
    fireEvent.click(screen.getByRole('button', { name: 'Water: daily' }))
    expect(await screen.findByText('Only the gardener changes this.')).toBeInTheDocument()
    expect(screen.queryByRole('menuitemradio')).toBeNull()
  })
})

describe('SidePanel', () => {
  function Page() {
    const [open, setOpen] = useState(false)
    return (
      <SidePanel open={open} title="Beans · Water" onClose={() => setOpen(false)} panel={<p>Every morning</p>}>
        <button type="button" onClick={() => setOpen(true)}>Open beans</button>
        <button type="button">Elsewhere</button>
      </SidePanel>
    )
  }
  it('opens beside the page, which stays usable; takes the focus and gives it back on Escape', () => {
    render(<Page />)
    const opener = screen.getByRole('button', { name: 'Open beans' })
    act(() => opener.focus())
    fireEvent.click(opener)
    const panel = screen.getByRole('complementary', { name: 'Beans · Water' })
    expect(within(panel).getByRole('heading', { name: 'Beans · Water' })).toHaveFocus()
    expect(screen.queryByRole('dialog')).toBeNull()  // not a modal
    expect(screen.getByRole('button', { name: 'Elsewhere' })).toBeVisible()
    fireEvent.keyDown(within(panel).getByText('Every morning'), { key: 'Escape' })
    expect(screen.queryByRole('complementary')).toBeNull()
    expect(opener).toHaveFocus()
  })
})

describe('ChangeBar', () => {
  function wrap(ui: React.ReactNode) {
    return render(<QueryClientProvider client={new QueryClient()}><PermissionProvider can={() => true}><NoticeScope>{ui}</NoticeScope></PermissionProvider></QueryClientProvider>)
  }
  const CHANGES = [
    { id: '1', text: 'Beans › Water (daily)', kind: 'add' as const },
    { id: '2', text: 'Kale › Weed', kind: 'remove' as const },
    { id: '3', text: 'Mint › Pick: weekly → daily', kind: 'change' as const, refused: 'mint is resting' },
    { id: '4', text: 'Mint › Water', kind: 'add' as const },
  ]
  it('shows nothing without changes', () => {
    wrap(<ChangeBar changes={[]} onDiscard={vi.fn()} onSave={vi.fn()} />)
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()
  })
  it('says the changes in words, needs a reason, saves them once with it, and discards', async () => {
    const onSave = vi.fn(async () => {})
    const onDiscard = vi.fn()
    wrap(<ChangeBar changes={CHANGES} onDiscard={onDiscard} onSave={onSave} />)
    const bar = screen.getByRole('region', { name: 'Unsaved changes' })
    expect(bar).toHaveTextContent('4 unsaved changes, 1 refused')
    expect(bar).toHaveTextContent('refused: mint is resting')
    expect(bar).toHaveTextContent('and 1 more')
    fireEvent.click(within(bar).getByRole('button', { name: 'Save' }))
    expect(onSave).not.toHaveBeenCalled()  // no reason yet
    fireEvent.change(within(bar).getByRole('textbox', { name: /Reason/ }), { target: { value: 'spring plan' } })
    await act(async () => { fireEvent.click(within(bar).getByRole('button', { name: 'Save' })) })
    expect(onSave).toHaveBeenCalledTimes(1)
    expect(onSave).toHaveBeenCalledWith('spring plan')
    fireEvent.click(within(bar).getByRole('button', { name: 'Review changes' }))
    const dialog = await screen.findByRole('dialog', { name: 'Review changes' })
    expect(dialog).toHaveTextContent('Mint › Water')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(within(bar).getByRole('button', { name: 'Discard' }))
    expect(onDiscard).toHaveBeenCalled()
  })
})
