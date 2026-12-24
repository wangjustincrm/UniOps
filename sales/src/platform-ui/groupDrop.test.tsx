import { cleanup, createEvent, fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { type ColumnDef, type QuerySpec } from './index'
import { QueryTable } from './patterns/QueryTable'
import { type FieldMeta, type ListMeta } from './resource/listMeta'
import type { Layout } from './resource/viewState'

// Grouping by drag and drop (user 2026-11-18; the bar 2026-12-01): a header's grip dropped on the chip bar groups by it, with the
// column menu's rules (groupable, MAX_GROUP_KEYS) and the same spec; a drop on another header still only moves
// the column; a grouping chip is dragged to another level, or onto "Drop here to remove" (a cancelled drag: nothing).

const f = (name: string, label: string, groupable: boolean): FieldMeta => ({
  name, label, type: 'text', enum_values: [], filterable: true, sortable: true, groupable, operators: ['eq'], in_row: true })
const meta: ListMeta = { version: 1, searchable: false, default_sort: [], fields: [
  f('code', 'Item code', true), f('price', 'Price', false), f('status', 'Status', true), f('kind', 'Kind', true), f('lot', 'Lot', true)] }
type Row = { id: number; code: string; price: string; status: string; kind: string; lot: string }
const rows: Row[] = [{ id: 1, code: 'A1', price: '9.50', status: 'Open', kind: 'X', lot: 'L1' }]
const columns: ColumnDef<Row, unknown>[] = ['code', 'price', 'status', 'kind', 'lot'].map((k) => ({ accessorKey: k, header: meta.fields.find((x) => x.name === k)!.label }))

function Harness({ initial, onSpec, onLayout }: { initial?: QuerySpec; onSpec: (s: QuerySpec) => void; onLayout: (l: Layout) => void }) {
  const [spec, setSpec] = useState<QuerySpec>(initial ?? { page: 2, pageSize: 50 })
  const [layout, setLayout] = useState<Layout>({ columns: [], hidden: [] })
  return <QueryTable<Row> ariaLabel="Things" columns={columns} rows={rows} total={1} spec={spec} layout={layout}
    onLayoutChange={(l) => { setLayout(l); onLayout(l) }} onSpecChange={(s) => { setSpec(s); onSpec(s) }}
    resource={{ basePath: '/things', meta: async () => meta }} rowKey={(r) => r.id} />
}
const setup = async (initial?: QuerySpec) => {
  const onSpec = vi.fn(); const onLayout = vi.fn()
  render(<QueryClientProvider client={new QueryClient()}><Harness initial={initial} onSpec={onSpec} onLayout={onLayout} /></QueryClientProvider>)
  await screen.findByRole('button', { name: 'Item code column menu' })
  return { onSpec, onLayout, last: (): QuerySpec => onSpec.mock.calls.at(-1)![0] }
}
/** A DataTransfer for jsdom: what one drag carries from its dragstart to its drop. */
const transfer = () => {
  const data = new Map<string, string>()
  return { data, dropEffect: 'none', effectAllowed: 'all', get types() { return [...data.keys()] },
    setData: (t: string, v: string) => { data.set(t, v) }, getData: (t: string) => data.get(t) ?? '' }
}
const grip = (id: string) => document.querySelector(`[data-column-grip="${id}"]`)!
const row = () => document.querySelector('[data-group-drop]') as HTMLElement | null
const dragHeaderTo = (id: string, target: () => Element) => {
  const dt = transfer()
  fireEvent.dragStart(grip(id), { dataTransfer: dt })
  const el = target()
  fireEvent.dragEnter(el, { dataTransfer: dt })
  fireEvent.dragOver(el, { dataTransfer: dt })
  fireEvent.drop(el, { dataTransfer: dt })
  fireEvent.dragEnd(grip(id), { dataTransfer: dt })
  return dt
}

describe('grouping by drag and drop', () => {
  it('the chip bar is a drop target only while a header is dragged, and says what a drop does', async () => {
    await setup()
    expect(row()).toBeNull()
    fireEvent.dragStart(grip('status'), { dataTransfer: transfer() })
    expect(row()).toHaveAttribute('data-group-drop', 'open')
    expect(screen.getByText('Drop here to group by Status')).toBeInTheDocument()
    fireEvent.dragEnd(grip('status'), { dataTransfer: transfer() })
    expect(row()).toBeNull()
  })

  it('a drop on the bar groups by the column — the same spec as the menu, page 1, and no column moved', async () => {
    const t = await setup()
    dragHeaderTo('status', () => row()!)
    const dropped = t.last()
    expect(dropped.group).toEqual([{ field: 'status', desc: false }])
    expect(dropped.page).toBe(1)
    expect(t.onLayout).not.toHaveBeenCalled()
    cleanup()
    const m = await setup()
    fireEvent.keyDown(screen.getByRole('button', { name: 'Status column menu' }), { key: 'Enter' })
    fireEvent.click(within(await screen.findByRole('menu')).getByText('Group ascending'))
    expect(m.last()).toEqual(dropped)
  })

  it('a drop on another header only moves the column', async () => {
    const t = await setup()
    dragHeaderTo('status', () => grip('code').closest('th')!)
    expect(t.onSpec).not.toHaveBeenCalled()
    expect(t.onLayout.mock.calls.at(-1)![0].columns.slice(0, 2)).toEqual(['status', 'code'])
  })

  it('refuses, with its reason, a column that cannot be grouped and a fourth level', async () => {
    const t = await setup()
    fireEvent.dragStart(grip('price'), { dataTransfer: transfer() })
    expect(row()).toHaveAttribute('data-group-drop', 'refused')
    expect(screen.getByText('Price cannot be grouped')).toBeInTheDocument()
    fireEvent.drop(row()!, { dataTransfer: transfer() })
    expect(t.onSpec).not.toHaveBeenCalled()
    fireEvent.dragEnd(grip('price'), { dataTransfer: transfer() })
    cleanup()
    const full = await setup({ page: 1, pageSize: 50, group: [{ field: 'code' }, { field: 'status' }, { field: 'kind' }] })
    fireEvent.dragStart(grip('lot'), { dataTransfer: transfer() })
    expect(screen.getByText('At most 3 groupings: remove one first')).toBeInTheDocument()
    fireEvent.drop(row()!, { dataTransfer: transfer() })
    expect(full.onSpec).not.toHaveBeenCalled()
  })

  it('a grouping chip dragged onto another changes the nesting; onto Drop here to remove, it is removed; a cancelled drag changes nothing', async () => {
    const t = await setup({ page: 1, pageSize: 50, group: [{ field: 'code' }, { field: 'status' }] })
    const chip = (id: string) => document.querySelector(`[data-group-chip="${id}"]`)!
    const dt = transfer()
    fireEvent.dragStart(chip('status'), { dataTransfer: dt })
    fireEvent.dragOver(chip('code'), { dataTransfer: dt })
    fireEvent.drop(chip('code'), { dataTransfer: dt })
    dt.dropEffect = 'move'
    fireEvent.dragEnd(chip('status'), { dataTransfer: dt })
    expect(t.last().group?.map((g) => g.field)).toEqual(['status', 'code'])
    const calls = t.onSpec.mock.calls.length
    const cancel = transfer()                              // Esc or a slip: the drag ends with no drop
    fireEvent.dragStart(chip('code'), { dataTransfer: cancel })
    fireEvent.dragEnd(chip('code'), { dataTransfer: cancel })
    expect(t.onSpec.mock.calls.length).toBe(calls)         // nothing changed
    const out = transfer()                                 // onto "Drop here to remove": removed
    fireEvent.dragStart(chip('code'), { dataTransfer: out })
    const bin = document.querySelector('[data-group-remove]')!
    fireEvent.dragOver(bin, { dataTransfer: out })
    fireEvent.drop(bin, { dataTransfer: out })
    expect(t.last().group?.map((g) => g.field)).toEqual(['status'])
  })
})

// The header's group button (user 2026-12-01): beside the sort, the same rule as the menu and the drop (groupRefusal).
// Grouped, the mark beside the name is the button, as a searched column's mark is (user 2026-12-17):
// not grouped → ascending → descending → not grouped.
describe("a header's group button", () => {
  const button = (id: string) => document.querySelector(`[data-column-group="${id}"]`) as HTMLButtonElement
  const mark = (level: number) => document.querySelector(`[data-column-grouped="${level}"]`) as HTMLButtonElement

  it('groups by the column as the next level; its mark then turns it descending, then stops grouping', async () => {
    const t = await setup({ page: 1, pageSize: 50, group: [{ field: 'code' }] })
    expect(button('status')).toHaveAccessibleName('Group by Status')
    fireEvent.click(button('status'))
    expect(t.last().group).toEqual([{ field: 'code' }, { field: 'status', desc: false }])
    expect(t.last().page).toBe(1)
    expect(button('status')).toBeNull()  // grouped: no second button in the expanded header, the mark is the button
    expect(mark(2)).toHaveAccessibleName('Grouped, level 2, ascending. Group by Status descending')
    fireEvent.click(mark(2))
    expect(t.last().group).toEqual([{ field: 'code' }, { field: 'status', desc: true }])
    expect(mark(2)).toHaveAccessibleName('Grouped, level 2, descending. Stop grouping by Status')
    fireEvent.click(mark(2))
    expect(t.last().group).toEqual([{ field: 'code' }])
    expect(mark(2)).toBeNull()
    expect(button('status')).toHaveAccessibleName('Group by Status')  // back in the expanded header
  })

  it('a column that cannot be grouped is refused alike by the header, the drop and the menu (and one that can is not)', async () => {
    const t = await setup()
    expect(button('price')).toHaveAttribute('aria-disabled', 'true')
    expect(button('price')).toHaveAttribute('title', 'Price cannot be grouped')
    fireEvent.click(button('price'))
    expect(t.onSpec).not.toHaveBeenCalled()
    fireEvent.dragStart(grip('price'), { dataTransfer: transfer() })
    expect(screen.getByRole('status')).toHaveTextContent(button('price').title)  // the same words
    fireEvent.dragEnd(grip('price'), { dataTransfer: transfer() })
    fireEvent.keyDown(screen.getByRole('button', { name: 'Price column menu' }), { key: 'Enter' })
    expect(within(await screen.findByRole('menu')).queryByText('Group ascending')).toBeNull()
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(button('status')).not.toHaveAttribute('aria-disabled')  // the admission half
  })

  it('a fourth level is refused at the header with the drop\'s words; a column already grouped can still be stopped', async () => {
    await setup({ page: 1, pageSize: 50, group: [{ field: 'code' }, { field: 'status' }, { field: 'kind' }] })
    expect(button('lot')).toHaveAttribute('title', 'At most 3 groupings: remove one first')
    expect(button('lot')).toHaveAttribute('aria-disabled', 'true')
    expect(button('kind')).toBeNull()  // grouped: its mark is the button, never refused
    expect(mark(3)).not.toHaveAttribute('aria-disabled')
    expect(mark(3)).toHaveAccessibleName('Grouped, level 3, ascending. Group by Kind descending')
  })

  it('← → along the header reach it, after the sort button', async () => {
    await setup()
    const sort = document.querySelector('[data-column-sort="status"]') as HTMLButtonElement
    sort.focus()
    fireEvent.keyDown(sort, { key: 'ArrowRight' })
    expect(document.activeElement).toBe(button('status'))
    button('price').focus()  // a refused one is reached too (its reason is its name)
    expect(document.activeElement).toBe(button('price'))
  })

  it('a tap on a collapsed header never groups', async () => {
    const t = await setup()
    const name = document.querySelector('[data-column-name="status"]') as HTMLElement
    const tap = createEvent.pointerDown(name)
    Object.defineProperty(tap, 'pointerType', { value: 'touch' })  // jsdom's pointer events carry no pointerType
    fireEvent(name, tap)
    fireEvent.click(name)  // expands the header: neither a sort nor a grouping
    expect(t.onSpec).not.toHaveBeenCalled()
    fireEvent.click(button('status'))  // the admission half: once expanded, its group button groups
    expect(t.last().group).toEqual([{ field: 'status', desc: false }])
  })
})


describe('the group button and columns that are not fields', () => {
  it('a column that is no field of the list (a selection or tools column) gets no group button; a field column does (the pair)', async () => {
    const extra: ColumnDef<Row, unknown>[] = [{ id: 'tools', header: () => <button type="button">Tools</button> }, ...columns]
    render(<QueryClientProvider client={new QueryClient()}>
      <QueryTable<Row> ariaLabel="Things" columns={extra} rows={rows} total={1} spec={{ page: 1, pageSize: 50 }} layout={{ columns: [], hidden: [] }}
        onLayoutChange={() => {}} onSpecChange={() => {}} resource={{ basePath: '/things', meta: async () => meta }} rowKey={(r) => r.id} />
    </QueryClientProvider>)
    await screen.findByRole('button', { name: 'Item code column menu' })
    expect(document.querySelector('[data-column-group="tools"]')).toBeNull()
    expect(document.querySelector('[data-column-group="code"]')).not.toBeNull()
    expect(document.querySelectorAll('button button')).toHaveLength(0)  // no button around the header's own control
  })
})
