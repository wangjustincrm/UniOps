import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ListPage, ViewsProvider, type ColumnDef } from './index'
import type { ViewsClient } from './resource/viewsApi'
import type { Filter, QuerySpec } from './resource/querySpec'

// A search that finds nothing in a view with its own filters, while rows outside the view match (user 2026-12-23:
// refunded orders were all Completed / Cancelled, which Open leaves out): the empty list says how many, and offers
// the same search without the view's filters.
type Row = { id: number; code: string; status: string; pay: string }
const rows: Row[] = [
  { id: 1, code: 'A', status: 'Open', pay: 'paid' }, { id: 2, code: 'B', status: 'Done', pay: 'refunded' },
  { id: 3, code: 'C', status: 'Done', pay: 'refunded' },
]
const match = (spec: QuerySpec) => rows.filter((r) => (spec.filters ?? []).every((f: Filter) =>
  f.op === 'not_in' ? !(f.value as string[]).includes(r[f.field as keyof Row] as string) : r[f.field as keyof Row] === f.value))
const views: ViewsClient = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() } as unknown as ViewsClient
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }, { accessorKey: 'status', header: 'Status' }, { accessorKey: 'pay', header: 'Pay' }]
const field = (name: string) => ({ name, label: name, type: 'text' as const, enum_values: [], filterable: true, sortable: true, groupable: false,
  operators: ['eq' as const, 'not_in' as const] })

function setup() {
  const list = vi.fn(async (spec: QuerySpec) => { const hit = match(spec); return { items: hit, total: hit.length } })
  const count = vi.fn(async (spec: QuerySpec) => ({ total: match(spec).length }))
  const resource = { basePath: '/things', list, count,
    meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [field('code'), field('status'), field('pay')],
      views: [{ key: 'open', name: 'Open', state: { filters: [{ field: 'status', op: 'not_in', value: ['Done'] }] } },
        { key: 'all', name: 'All', state: {} }] }) }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={qc}><ViewsProvider client={views}>
    <ListPage<Row> resource={resource as never} columns={columns} title="Things" />
  </ViewsProvider></QueryClientProvider>)
  return { list, count }
}

describe('an empty search in a view', () => {
  it('says how many rows match outside the view, and Search all runs it without the view filters', async () => {
    const { list, count } = setup()
    await screen.findByText('A')
    fireEvent.click(screen.getByRole('button', { name: 'Search Pay' }))
    const value = await screen.findByLabelText(/pay: value/i)
    fireEvent.change(value, { target: { value: 'refunded' } })
    fireEvent.keyDown(value, { key: 'Enter' })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No rows match in "Open"')).toBeInTheDocument()
    expect(await screen.findByText(/2 rows match outside this view/)).toBeInTheDocument()
    expect(count).toHaveBeenCalledWith(expect.objectContaining({ filters: [expect.objectContaining({ field: 'pay', value: 'refunded' })] }))
    fireEvent.click(screen.getByRole('button', { name: 'Search all (2)' }))
    expect(await screen.findByText('B')).toBeInTheDocument()
    expect(screen.getByText('C')).toBeInTheDocument()
    expect(list).toHaveBeenLastCalledWith(expect.objectContaining({ filters: [expect.objectContaining({ field: 'pay' })] }))
  })

  it('a new search still loading over the empty one asks for no count of its own', async () => {
    const { list, count } = setup()
    await screen.findByText('A')
    fireEvent.click(screen.getByRole('button', { name: 'Search Pay' }))
    const value = await screen.findByLabelText(/pay: value/i)
    fireEvent.change(value, { target: { value: 'refunded' } })
    fireEvent.keyDown(value, { key: 'Enter' })
    fireEvent.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText(/2 rows match outside this view/)).toBeInTheDocument()
    const asked = count.mock.calls.length
    list.mockImplementation(() => new Promise(() => {}))  // the next list never arrives: the empty one stays as placeholder
    const box = screen.getByRole('textbox', { name: 'Search' })
    fireEvent.change(box, { target: { value: 'zzz' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(list.mock.calls.at(-1)?.[0]).toEqual(expect.objectContaining({ search: 'zzz' })))
    await new Promise((r) => setTimeout(r, 50))
    expect(count).toHaveBeenCalledTimes(asked)
  })

  it('the view alone empty: no count, no Search all', async () => {
    const { count } = setup()
    await screen.findByText('A')
    await waitFor(() => expect(screen.queryByRole('button', { name: /Search all/ })).toBeNull())
    expect(count).not.toHaveBeenCalled()
  })
})
