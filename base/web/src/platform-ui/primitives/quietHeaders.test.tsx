import { describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import { act, cleanup, createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { DataTable, type ColumnDef } from './DataTable'
import { CLOSE_DELAY } from './ColumnHeader'

// Column headers (the user, 2026-11-30, mockup v7, revised twice): the header cell is its name (never cut at rest; two
// lines, then …, only in a column a person made narrower) and what is on; pointed at or focused — never left open by a
// click — the header itself expands over the next headers with the whole name and its tools: one sort button (none →
// ascending → descending → none). No column changes width. Its right edge resizes the column where widths are kept.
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
  const expanded = (name: string) => head(name).querySelector<HTMLElement>('[data-column-head]')
  const label = (name: string) => head(name).querySelector<HTMLElement>('[data-column-label]')!
  return { onSortChange, onSortClear, onWidthsChange, head, strip, expanded, label }
}

// A pointer at a place (jsdom's pointer events carry no position; its layout is all zero: x 0, y 0 is the cell).
function at(e: Event, x: number, y: number) {
  Object.defineProperties(e, { clientX: { value: x }, clientY: { value: y } })
  return e
}

// A left-button press (jsdom's pointer events carry no button or position of their own).
function press(el: HTMLElement) {
  const e = createEvent.pointerDown(el)
  Object.defineProperties(e, { button: { value: 0 }, clientX: { value: 100 } })
  return e
}

describe('column headers', () => {
  it('at rest: the name once, whole, and what is on; the tools closed; no tool takes room in the cell', () => {
    const { head, strip, expanded, label } = table()
    expect(head('Code').textContent?.match(/Code/g)).toHaveLength(1)             // the name once (the tools hold none)
    expect(expanded('Code')).toBeNull()
    expect(label('Code')).toHaveClass('whitespace-nowrap')                        // never cut: the column fits its name
    expect(label('Code')).not.toHaveClass('line-clamp-2')
    expect(strip('Code').closest('th')).toBe(head('Code'))
    expect(strip('Code')).toHaveClass('invisible', 'absolute')
    expect(within(strip('Code')).getByRole('button', { name: 'code menu' })).toBeInTheDocument()  // the list's tools are in it
    expect(within(head('EA')).getByText('searched').closest('[data-column-strip]')).toBeNull()   // a mark is in the cell
    expect(within(head('Code')).queryByRole('img', { name: /sorted/ })).toBeNull()               // not sorted: no arrow
  })

  it('a column made narrower than its name: the name wraps to two lines, then is cut', () => {
    const { label } = table({ widths: { code: 60 } })
    expect(label('Code')).toHaveClass('line-clamp-2', 'whitespace-normal')
    expect(label('EA')).toHaveClass('whitespace-nowrap')                          // a column with no set width fits its name
  })

  it('a touch screen: the resize edge is grabbed only while the header is expanded, then wider', () => {
    const { head } = table({ widths: { code: 90 } })
    const edge = () => within(head('Code')).getByRole('separator', { name: 'Width of Code' })
    expect(edge()).toHaveClass('pointer-coarse:pointer-events-none')
    fireEvent.pointerEnter(head('Code'))
    expect(edge()).toHaveClass('pointer-coarse:w-6')
    expect(edge()).not.toHaveClass('pointer-coarse:pointer-events-none')
  })

  it('a tap on the name expands it and never sorts; a tap elsewhere closes it', () => {
    const { head, expanded, onSortChange } = table()
    const name = within(head('Code')).getByRole('button', { name: 'Code' })
    const tap = createEvent.pointerDown(name)
    Object.defineProperty(tap, 'pointerType', { value: 'touch' })  // jsdom's pointer events carry no pointerType
    fireEvent(name, tap)
    fireEvent.click(name)
    expect(expanded('Code')).not.toBeNull()
    expect(onSortChange).not.toHaveBeenCalled()
    fireEvent.pointerDown(document.body)
    expect(expanded('Code')).toBeNull()
  })

  it('pointing expands the header over the next ones, the cell holding its size; it closes a moment after the pointer leaves', async () => {
    const { head, strip, expanded, label } = table({ widths: { code: 90 } })
    fireEvent.pointerEnter(head('Code'))
    expect(strip('Code')).toHaveClass('visible')
    expect(expanded('Code')).toHaveAttribute('data-column-head', 'right')       // over the next headers (room on the right)
    expect(expanded('Code')).toHaveClass('absolute', 'bg-primary-50', 'rounded-t-md')  // the header itself, a tab (V3), not a pill
    expect(head('Code').querySelector('[data-column-tint]')).not.toBeNull()       // its column's cells, faintly tinted
    expect(head('Code').querySelector('[data-column-held]')).toHaveTextContent('Code')  // what the name gave the column, held
    expect(strip('Code').parentElement).toBe(expanded('Code'))                   // its tools after the name, in it
    expect(label('Code')).toHaveClass('whitespace-nowrap')                        // the whole name
    expect(head('Code').querySelector('[data-column-width]')).toHaveStyle({ width: '90px' })  // the column keeps its width
    fireEvent.pointerDown(within(head('Code')).getByRole('button', { name: 'Code' }))  // a click: its focus opens nothing more
    within(head('Code')).getByRole('button', { name: 'Code' }).focus()
    fireEvent.pointerLeave(head('Code'))
    expect(strip('Code')).toHaveClass('visible')                                   // not at once: the pointer can reach it
    await waitFor(() => expect(strip('Code')).toHaveClass('invisible'), { timeout: CLOSE_DELAY * 4 })
    expect(expanded('Code')).toBeNull()
    expect(head('Code').querySelector('[data-column-tint], [data-column-held]')).toBeNull()
  })

  it('one sort: none → ascending → descending → none; sorted, its teal arrow beside the name is the button (no second one)', () => {
    let t = table()
    fireEvent.click(within(t.strip('Code')).getByRole('button', { name: 'Sort Code ascending' }))
    expect(t.onSortChange).toHaveBeenLastCalledWith({ id: 'code', desc: false })
    document.body.innerHTML = ''
    t = table({ sort: { id: 'code', desc: false } })
    expect(within(t.strip('Code')).queryByRole('button', { name: /Sort Code|Clear the sort/ })).toBeNull()  // the mark only (user 2026-12-17)
    fireEvent.click(within(t.head('Code')).getByRole('button', { name: 'Sorted ascending. Sort Code descending' }))
    expect(t.onSortChange).toHaveBeenLastCalledWith({ id: 'code', desc: true })
    document.body.innerHTML = ''
    t = table({ sort: { id: 'code', desc: true } })
    fireEvent.click(within(t.head('Code')).getByRole('button', { name: 'Sorted descending. Clear the sort on Code' }))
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

  it('resizing collapses it: the guide line, then the cells, are what matter', () => {
    const { head, strip, expanded } = table({ widths: { code: 120 } })
    fireEvent.pointerEnter(head('Code'))
    expect(expanded('Code')).not.toBeNull()
    fireEvent.keyDown(within(head('Code')).getByRole('separator', { name: 'Width of Code' }), { key: 'ArrowRight' })
    expect(expanded('Code')).toBeNull()
    expect(strip('Code')).toHaveClass('invisible')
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

  it('a drag the browser cancels (a touch taken for a scroll) changes nothing and leaves nothing listening', () => {
    const { head, onWidthsChange } = table({ widths: { code: 120 } })
    const edge = within(head('Code')).getByRole('separator', { name: 'Width of Code' })
    fireEvent(edge, press(edge))
    expect(edge.firstElementChild).toHaveClass('bg-primary-600')                  // the guide line: resizing
    fireEvent(window, new Event('pointercancel'))
    expect(edge.firstElementChild).not.toHaveClass('bg-primary-600')              // not stuck resizing
    fireEvent(window, new Event('pointerup'))
    expect(onWidthsChange).not.toHaveBeenCalled()                                 // nothing kept, no listener left
  })

  it('a header that goes mid-drag lets go of the window', () => {
    const { head, onWidthsChange } = table({ widths: { code: 120 } })
    const edge = within(head('Code')).getByRole('separator', { name: 'Width of Code' })
    fireEvent(edge, press(edge))
    expect(edge.firstElementChild).toHaveClass('bg-primary-600')
    document.body.innerHTML = ''
    cleanup()
    fireEvent(window, new Event('pointerup'))
    expect(onWidthsChange).not.toHaveBeenCalled()
  })

  it('leaving it, then coming back onto the part that covers the next header, does not keep it open (the next is reachable)', async () => {
    const { head, expanded } = table({ widths: { code: 90 } })
    fireEvent.pointerEnter(head('Code'))
    expect(expanded('Code')).not.toBeNull()
    fireEvent.pointerLeave(head('Code'))
    fireEvent(head('Code'), at(createEvent.pointerOver(head('Code')), 400, 10))  // past its real edge: over the next header
    expect(expanded('Code')).toBeNull()                                            // at once, not after its 0.3 s
    fireEvent.pointerEnter(head('EA'))
    expect(expanded('EA')).not.toBeNull()
  })

  it('coming back onto its own cell while it closes keeps it open', () => {
    const { head, expanded } = table({ widths: { code: 90 } })
    fireEvent.pointerEnter(head('Code'))
    fireEvent.pointerLeave(head('Code'))
    fireEvent(head('Code'), at(createEvent.pointerOver(head('Code')), 0, 0))     // its own cell
    expect(expanded('Code')).not.toBeNull()
  })

  it('its menu closing with the pointer outside closes it at once', async () => {
    const { head, strip, expanded } = table({ widths: { code: 90 } })
    fireEvent.pointerEnter(head('Code'))
    const menu = within(strip('Code')).getByRole('button', { name: 'code menu' })
    menu.setAttribute('aria-expanded', 'true')                                     // its menu open, the pointer in it: a
    await act(() => new Promise((r) => setTimeout(r, CLOSE_DELAY * 2)))           // portal, so React sees no leave
    expect(expanded('Code')).not.toBeNull()                                        // stays while its menu is open
    menu.setAttribute('aria-expanded', 'false')                                    // a choice made: the menu closes
    await act(() => new Promise((r) => setTimeout(r, CLOSE_DELAY / 3)))
    expect(expanded('Code')).toBeNull()
  })

  it("the table's own columns (a row's checkbox, its ⋯) have no least width: only as wide as what they hold", () => {
    const cols: ColumnDef<Row, unknown>[] = [{ id: '__select', header: () => <input type="checkbox" aria-label="all" /> }, ...columns]
    const { container } = render(<DataTable<Row> ariaLabel="Sel" columns={cols} rows={rows} rowKey={(r) => r.id} widths={{}} onWidthsChange={() => {}} />)
    const least = (col: string) => container.querySelector(`thead th[data-col="${col}"]`)!.firstElementChild  // the least-width spacer
    expect(least('__select')).toHaveStyle({ width: '0px' })
    expect(least('code')).toHaveStyle({ width: '60px' })                          // a column of data: 60 px at least
  })

  it("the checkbox column's header is its select-all box only: no name button, no tools, nothing interactive inside another", () => {
    const cols: ColumnDef<Row, unknown>[] = [{ id: '__select', header: () => <input type="checkbox" aria-label="Select all" /> }, ...columns]
    const { container } = render(<DataTable<Row> ariaLabel="Sel" columns={cols} rows={rows} rowKey={(r) => r.id} sortable={['code']}
      sort={null} onSortChange={() => {}} onWidthsChange={() => {}} widths={{}} headerAddon={(id) => <button type="button">{id} menu</button>}
      columnGroup={() => ({ level: 0, refusal: null, icon: <span>G</span>, onToggle: () => {} })} />)
    const th = container.querySelector('thead th[data-col="__select"]')!
    expect(th.querySelector('[data-column-name], [data-column-strip], [data-column-resize]')).toBeNull()
    const interactive = 'button, a[href], input, select, textarea, [role="checkbox"], [role="button"], [tabindex]:not([tabindex="-1"])'
    for (const el of th.querySelectorAll<HTMLElement>(interactive)) expect(el.parentElement?.closest(interactive)).toBeNull()
    expect(container.querySelector('thead th[data-col="code"] [data-column-group]')).not.toBeNull()  // a column of data keeps them
  })

  it('mounting reads the cell padding once per look, not once per header (a list has many, in every open tab)', () => {
    const spy = vi.spyOn(window, 'getComputedStyle')
    const many: ColumnDef<Row, unknown>[] = Array.from({ length: 12 }, (_, i) => ({ id: `c${i}`, header: `C${i}`, accessorFn: (r: Row) => r.code }))
    render(<DataTable<Row> ariaLabel="Many" columns={many} rows={rows} rowKey={(r) => r.id} widths={{}} onWidthsChange={() => {}} />)
    const onHeaders = spy.mock.calls.filter(([el]) => (el as Element).tagName === 'TH').length
    spy.mockRestore()
    expect(onHeaders).toBeLessThanOrEqual(1)  // 12 headers, one look: read once (or already known)
  })

  it('a resize (zoom, root font size, a breakpoint) reads the padding again', () => {
    const many: ColumnDef<Row, unknown>[] = Array.from({ length: 3 }, (_, i) => ({ id: `c${i}`, header: `C${i}`, accessorFn: (r: Row) => r.code }))
    const { unmount } = render(<DataTable<Row> ariaLabel="A" columns={many} rows={rows} rowKey={(r) => r.id} widths={{}} onWidthsChange={() => {}} />)
    unmount()  // its look's padding is known now
    window.dispatchEvent(new Event('resize'))
    const spy = vi.spyOn(window, 'getComputedStyle')
    render(<DataTable<Row> ariaLabel="B" columns={many} rows={rows} rowKey={(r) => r.id} widths={{}} onWidthsChange={() => {}} />)
    const onHeaders = spy.mock.calls.filter(([el]) => (el as Element).tagName === 'TH').length
    spy.mockRestore()
    expect(onHeaders).toBeGreaterThan(0)  // read again after the resize (once per look: the frozen first column is one,
    expect(onHeaders).toBeLessThanOrEqual(2)  // the others another), never once per header
  })

  it('a table that keeps no widths has a plain divider, no resize edge', () => {
    render(<DataTable<Row> ariaLabel="Plain" columns={columns} rows={rows} rowKey={(r) => r.id} />)
    expect(screen.queryByRole('separator')).toBeNull()
    expect(screen.getByRole('columnheader', { name: 'Code' }).querySelector('[data-column-strip]')).toBeNull()  // nothing to open
  })
})

// A sorted or grouped column's mark is its button (user 2026-12-17): never by accident on a touch screen, never leaving
// a keyboard focus on nothing, never a second Tab stop.
describe("a header's sort and group marks", () => {
  const tap = (el: HTMLElement) => {
    const e = createEvent.pointerDown(el)
    Object.defineProperty(e, 'pointerType', { value: 'touch' })  // jsdom's pointer events carry no pointerType
    fireEvent(el, e)
    fireEvent.click(el)
  }
  const grouped = (onToggle = vi.fn()) => ({ level: 1, desc: false, refusal: null, icon: <span>G</span>, onToggle })

  it('a tap on a collapsed header\'s mark only expands it; once expanded, a tap on the mark acts (the pair)', () => {
    const onToggle = vi.fn()
    const onSortChange = vi.fn()
    render(<DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
      sort={{ id: 'code', desc: false }} onSortChange={onSortChange} onSortClear={() => {}} columnGroup={(id) => (id === 'code' ? grouped(onToggle) : undefined)} />)
    const head = screen.getByRole('columnheader', { name: /^Code/ })
    const sortMark = head.querySelector<HTMLElement>('[data-column-sorted]')!
    const groupMark = head.querySelector<HTMLElement>('[data-column-grouped]')!
    tap(sortMark)
    expect(onSortChange).not.toHaveBeenCalled()
    expect(head.querySelector('[data-column-strip]')).toHaveClass('visible')  // the tap expanded it, nothing more
    tap(groupMark)                                                              // expanded now: a tap acts
    expect(onToggle).toHaveBeenCalledTimes(1)
    cleanup()
    const onToggle2 = vi.fn()
    render(<DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
      sort={null} onSortChange={() => {}} onSortClear={() => {}} columnGroup={(id) => (id === 'code' ? grouped(onToggle2) : undefined)} />)
    const head2 = screen.getByRole('columnheader', { name: /^Code/ })
    tap(head2.querySelector<HTMLElement>('[data-column-grouped]')!)              // collapsed: the group mark too
    expect(onToggle2).not.toHaveBeenCalled()
    expect(head2.querySelector('[data-column-strip]')).toHaveClass('visible')
  })

  it('both marks at once, the group one with its level; ← → go name → sort mark → group mark → the strip', () => {
    render(<DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
      sort={{ id: 'code', desc: true }} onSortChange={() => {}} onSortClear={() => {}} columnGroup={(id) => (id === 'code' ? grouped() : undefined)}
      headerAddon={(id) => <button type="button">{id} menu</button>} />)
    const head = screen.getByRole('columnheader', { name: /^Code/ })
    const name = within(head).getByRole('button', { name: 'Code' })
    expect(within(head).getByRole('button', { name: 'Sorted descending. Clear the sort on Code' })).toBeInTheDocument()
    expect(within(head).getByRole('button', { name: 'Grouped, level 1, ascending. Group by Code descending' })).toHaveTextContent('G1')
    fireEvent.keyDown(document.body, { key: 'Tab' })
    act(() => name.focus())
    fireEvent.keyDown(name, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(head.querySelector('[data-column-sorted]'))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(head.querySelector('[data-column-grouped]'))
    fireEvent.keyDown(document.activeElement!, { key: 'ArrowRight' })
    expect(within(head).getByRole('button', { name: 'code menu' })).toHaveFocus()
  })

  it('a press that removes the pressed button puts the keyboard focus back on the name', async () => {
    const Live = () => {
      const [sort, setSort] = useState<{ id: string; desc: boolean } | null>({ id: 'code', desc: true })
      return <DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
        sort={sort} onSortChange={setSort} onSortClear={() => setSort(null)} />
    }
    render(<Live />)
    const head = screen.getByRole('columnheader', { name: /^Code/ })
    const mark = head.querySelector<HTMLElement>('[data-column-sorted]')!
    act(() => mark.focus())
    fireEvent.click(mark)  // descending → off: the mark goes
    expect(head.querySelector('[data-column-sorted]')).toBeNull()
    await waitFor(() => expect(within(head).getByRole('button', { name: 'Code' })).toHaveFocus())
  })

  it('one Tab stop per header after a sort is cleared, with no list tools (a DataTable used on its own)', () => {
    const Live = () => {
      const [sort, setSort] = useState<{ id: string; desc: boolean } | null>({ id: 'code', desc: true })
      return <DataTable<Row> ariaLabel="Items" columns={columns} rows={rows} rowKey={(r) => r.id} sortable={['code']}
        sort={sort} onSortChange={setSort} onSortClear={() => setSort(null)} />
    }
    render(<Live />)
    const head = screen.getByRole('columnheader', { name: /^Code/ })
    fireEvent.click(head.querySelector<HTMLElement>('[data-column-sorted]')!)
    const back = head.querySelector<HTMLElement>('[data-column-sort]')!  // the strip's sort button, back again
    expect(back).toHaveAttribute('tabindex', '-1')
  })
})
