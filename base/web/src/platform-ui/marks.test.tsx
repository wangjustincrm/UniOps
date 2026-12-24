import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ListPage, Mark, SHOWN_ONLY_TIP, ViewsProvider, mark, type ColumnDef } from './index'
import type { ViewsClient } from './resource/viewsApi'
import type { QuerySpec } from './resource/querySpec'

// A label in a list is searchable (a Mark with its filter, or the column's own value) or drawn as shown only: grey,
// dashed, its tip saying no search finds it.
type Row = { id: number; code: string; status: string; over: number }
const OVER = mark('Late', { field: 'over', op: 'gt', value: '0' })
const views: ViewsClient = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() } as unknown as ViewsClient
const columns: ColumnDef<Row, unknown>[] = [
  { accessorKey: 'code', header: 'Code' },
  { accessorKey: 'status', header: 'Status', meta: { marks: [OVER] }, cell: ({ row: { original: r } }) => (
    <span><Mark of="column" tone="success">{r.status}</Mark>{r.over > 0 && <Mark of={OVER} tone="warning">Late {r.over}</Mark>}
      <Mark of={null}>note</Mark></span>) },
]
const field = (name: string, label: string, type: 'text' | 'number') => ({ name, label, type, enum_values: [], filterable: true,
  sortable: true, groupable: false, operators: type === 'number' ? ['eq' as const, 'gt' as const] : ['eq' as const, 'contains' as const] })

describe('Mark', () => {
  it('searchable: a badge; shown only: grey and dashed, and its tip says it cannot be searched', () => {
    render(<><Mark of="column" tone="success">Paid</Mark><Mark of={null} title="By the gateway">auto</Mark></>)
    expect(screen.getByText('Paid').closest('[data-mark]')).toHaveAttribute('data-mark', 'searchable')
    const only = screen.getByText('auto')
    expect(only).toHaveAttribute('data-mark', 'shown-only')
    expect(only.className).toMatch(/border-dashed/)
    expect(only).toHaveAttribute('title', `By the gateway · ${SHOWN_ONLY_TIP}`)
  })
})

describe("a column's marks", () => {
  it("its search offers them; a mark ticked searches with its filter and its chip says the mark's name", async () => {
    const list = vi.fn(async (spec: QuerySpec) => {
      const rows: Row[] = [{ id: 1, code: 'A', status: 'Done', over: 3 }, { id: 2, code: 'B', status: 'Done', over: 0 }]
      const hit = (spec.filters ?? []).some((f) => f.field === 'over') ? rows.filter((r) => r.over > 0) : rows
      return { items: hit, total: hit.length }
    })
    const resource = { basePath: '/things', list,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], views: [],
        fields: [field('code', 'Code', 'text'), field('status', 'Status', 'text'), field('over', 'Days late', 'number')] }) }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={views}>
      <ListPage<Row> resource={resource} columns={columns} title="Things" />
    </ViewsProvider></QueryClientProvider>)
    await screen.findByText('B')
    fireEvent.click(screen.getByRole('button', { name: 'Search Status' }))
    const dialog = await screen.findByRole('dialog', { name: 'Search Status' })
    const box = within(dialog).getByRole('checkbox', { name: 'Late' })
    expect(box).not.toBeChecked()
    fireEvent.click(box)
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({
      filters: [expect.objectContaining({ field: 'over', op: 'gt', value: '0' })] })))
    await waitFor(() => expect(screen.queryByText('B')).toBeNull())
    expect(screen.getAllByText('Late').length).toBeGreaterThan(0)  // the chip: the mark's name, not "Days late > 0"
    expect(screen.getByRole('button', { name: /Edit search: Late/ })).toBeInTheDocument()  // the column shows it is searched
  })

  it("a mark goes on and off alone (another search on its field stays), and a saved view's mark says its name", async () => {
    const list = vi.fn(async () => ({ items: [{ id: 1, code: 'A', status: 'Done', over: 3 }], total: 1 }))
    const saved: ViewsClient = { ...views, list: async () => [{ id: 1, resource: 'things', name: 'Mine', is_default: true, sort: 0, version: 1, stale: false,
      state: { version: 1, sort: [], group: [], pageSize: 50, columns: [], hidden: [],
        filters: [{ field: 'over', op: 'gt', value: '0' }, { field: 'over', op: 'lt', value: '9' }] } }] } as unknown as ViewsClient
    const resource = { basePath: '/things', list,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], views: [],
        fields: [field('code', 'Code', 'text'), field('status', 'Status', 'text'), field('over', 'Days late', 'number')] }) }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={saved}>
      <ListPage<Row> resource={resource as never} columns={columns} title="Things" />
    </ViewsProvider></QueryClientProvider>)
    await screen.findByText('A')
    expect(screen.getByRole('button', { name: /Edit search: Late/ })).toBeInTheDocument()  // no label saved: the mark's name
    fireEvent.click(screen.getByRole('button', { name: /Edit search: Late/ }))
    const box = within(await screen.findByRole('dialog', { name: 'Search Status' })).getByRole('checkbox', { name: 'Late' })
    expect(box).toBeChecked()
    fireEvent.click(box)
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({
      filters: [expect.objectContaining({ field: 'over', op: 'lt', value: '9' })] })))  // only the mark's own filter went
  })

  it("a view's filter with the server's typed value (true, not 'true') is the mark: lit, named, and ticking adds no second filter", async () => {
    const GONE = mark('Assigned to someone gone', { field: 'gone', op: 'eq', value: 'true' })
    const cols: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' },
      { accessorKey: 'status', header: 'Status', meta: { marks: [GONE] } }]
    const list = vi.fn(async () => ({ items: [{ id: 1, code: 'A', status: 'Done', over: 0 }], total: 1 }))
    const saved: ViewsClient = { ...views, list: async () => [{ id: 1, resource: 'things', name: 'Gone', is_default: true, sort: 0, version: 1, stale: false,
      state: { version: 1, sort: [], group: [], pageSize: 50, columns: [], hidden: [], filters: [{ field: 'gone', op: 'eq', value: true }] } }] } as unknown as ViewsClient
    const resource = { basePath: '/things', list,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], views: [],
        fields: [field('code', 'Code', 'text'), field('status', 'Status', 'text'),
          { name: 'gone', label: 'Gone', type: 'boolean', enum_values: [], filterable: true, sortable: false, groupable: false, operators: ['eq'] }] }) }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={saved}>
      <ListPage<Row> resource={resource as never} columns={cols} title="Things" />
    </ViewsProvider></QueryClientProvider>)
    await screen.findByText('A')
    const head = screen.getByRole('button', { name: /Edit search: Assigned to someone gone/ })  // named, not "Gone is true"
    fireEvent.click(head)
    const box = within(await screen.findByRole('dialog', { name: 'Search Status' })).getByRole('checkbox', { name: 'Assigned to someone gone' })
    expect(box).toBeChecked()
    const gone = (c: unknown[]) => ((c[0] as QuerySpec).filters ?? []).filter((x) => x.field === 'gone').length
    expect(gone(list.mock.lastCall!)).toBe(1)
    fireEvent.click(box)  // off: the one filter goes; it never became two
    await waitFor(() => expect(gone(list.mock.lastCall!)).toBe(0))
    expect(list.mock.calls.every((c) => gone(c) <= 1)).toBe(true)
  })
})

// A mark is usable only when THIS person can search by its field (markUsable): else no choice, a shown-only cell, and
// its filter is never sent — a view's is dropped.
describe('a mark this person cannot search by', () => {
  const setup = (over: Record<string, unknown>, access?: Record<string, { level: string; reason: null }>) => {
    const list = vi.fn(async () => ({ items: [{ id: 1, code: 'A', status: 'Done', over: 3 }], total: 1 }))
    const saved: ViewsClient = { ...views, list: async () => [{ id: 1, resource: 'things', name: 'Mine', is_default: true, sort: 0, version: 1, stale: false,
      state: { version: 1, sort: [], group: [], pageSize: 50, columns: [], hidden: [], filters: [{ field: 'over', op: 'gt', value: '0' }] } }] } as unknown as ViewsClient
    const resource = { basePath: '/things', list,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], views: [], field_access: access,
        fields: [field('code', 'Code', 'text'), field('status', 'Status', 'text'), { ...field('over', 'Days late', 'number'), ...over }] }) }
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={saved}>
      <ListPage<Row> resource={resource as never} columns={columns} title="Things" />
    </ViewsProvider></QueryClientProvider>)
    return list
  }
  const sentOver = (list: ReturnType<typeof vi.fn>) => list.mock.calls.some((c) => ((c[0] as QuerySpec).filters ?? []).some((x) => x.field === 'over'))
  const openStatus = async (name: RegExp) => {
    fireEvent.click(screen.getByRole('button', { name }))
    return within(await screen.findByRole('dialog', { name: 'Search Status' }))
  }

  it.each([
    ['its field is not filterable', { filterable: false }, undefined],
    ['its field is masked for this person', {}, { over: { level: 'masked', reason: null } }],
  ])('%s: no choice, a dashed cell, and no request carries its filter (a view\'s is dropped)', async (_why, over, access) => {
    const list = setup(over, access)
    await screen.findByText('A')
    expect(screen.getByText('Late 3')).toHaveAttribute('data-mark', 'shown-only')
    expect(screen.getByText('Late 3').className).toMatch(/border-dashed/)
    expect(screen.queryByRole('button', { name: /Edit search: Late/ })).toBeNull()
    const dialog = await openStatus(/^Search Status/)
    expect(dialog.queryByRole('checkbox', { name: 'Late' })).toBeNull()
    expect(list).toHaveBeenCalled()
    expect(sentOver(list)).toBe(false)
  })

  it('admit: the same list with the field usable offers the choice, draws a solid mark, and sends the view\'s filter', async () => {
    const list = setup({})
    await screen.findByText('A')
    expect(screen.getByText('Late 3').closest('[data-mark]')).toHaveAttribute('data-mark', 'searchable')
    expect(sentOver(list)).toBe(true)
    const dialog = await openStatus(/Edit search: Late/)
    expect(dialog.getByRole('checkbox', { name: 'Late' })).toBeChecked()
  })
})
