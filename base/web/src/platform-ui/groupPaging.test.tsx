import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ListPage, ViewsProvider, type ColumnDef } from './index'
import type { ViewsClient } from './resource/viewsApi'
import type { QuerySpec } from './resource/querySpec'

// A grouped list pages its groups, each group its own rows: no group is cut off by a page of the list.
type Row = { id: number; code: string; status: string }
const all: Row[] = Array.from({ length: 120 }, (_, i) => ({ id: i + 1, code: `R-${i + 1}`, status: i < 110 ? 'Open' : 'Closed' }))
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }, { accessorKey: 'status', header: 'Status' }]
const grouped: ViewsClient = {
  list: async () => [{ id: 1, resource: 'things', name: 'By status', is_default: true, sort: 0, version: 1, stale: false,
    state: { version: 1, sort: [], group: [{ field: 'status' }], filters: [], pageSize: 50, columns: [], hidden: [] } }],
  create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn(),
} as unknown as ViewsClient
const field = (name: string, groupable: boolean) => ({ name, label: name === 'status' ? 'Status' : 'Code', type: 'text' as const, enum_values: [],
  filterable: true, sortable: true, groupable, operators: ['eq' as const] })

function setup() {
  const list = vi.fn(async (spec: QuerySpec) => {
    const rows = spec.within ? all.filter((r) => r.status === spec.within![0]) : all
    return {
      items: rows.slice((spec.page - 1) * spec.pageSize, spec.page * spec.pageSize), total: rows.length,
      ...(spec.group?.length && !spec.within ? { groups: [{ key: ['Open'], count: 110 }, { key: ['Closed'], count: 10 }] } : {}),
    }
  })
  const resource = {
    basePath: '/things', list,
    meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [field('code', false), field('status', true)], views: [] }),
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={qc}><ViewsProvider client={grouped}>
    <ListPage<Row> resource={resource} columns={columns} title="Things" />
  </ViewsProvider></QueryClientProvider>)
  return list
}

describe('a grouped list', () => {
  it('shows every group folded, with its whole count, and no pages', async () => {
    const list = setup()
    const open = await screen.findByRole('button', { name: /Status:\s*Open\s*110/ })
    expect(open).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('button', { name: /Status:\s*Closed\s*10/ })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('R-1')).toBeNull()
    expect(screen.queryByText(/of 120/)).toBeNull()  // no pager: the groups are the pages
    // The list itself reads its groups only.
    expect(list.mock.calls.every(([s]) => s.within === undefined && s.pageSize === 1)).toBe(true)
  })

  it('a group opened reads its own rows, 50 at a time, until all are shown; folded, they go', async () => {
    const list = setup()
    const open = await screen.findByRole('button', { name: /Status:\s*Open\s*110/ })
    fireEvent.click(open)
    expect(await screen.findByText('R-50')).toBeInTheDocument()
    expect(screen.queryByText('R-51')).toBeNull()
    expect(screen.getByText('50 of 110')).toBeInTheDocument()
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ within: ['Open'], page: 1, pageSize: 50, group: [{ field: 'status', desc: false }] }))
    fireEvent.click(screen.getByRole('button', { name: 'Show 50 more' }))
    expect(await screen.findByText('R-100')).toBeInTheDocument()
    expect(list).toHaveBeenCalledWith(expect.objectContaining({ within: ['Open'], page: 2 }))
    fireEvent.click(screen.getByRole('button', { name: 'Show 10 more' }))
    expect(await screen.findByText('R-110')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole('button', { name: /more$/ })).toBeNull())
    expect(screen.queryByText('R-111')).toBeNull()  // the other group's rows: not until it is opened
    fireEvent.click(screen.getByRole('button', { name: /Status:\s*Closed\s*10/ }))
    expect(await screen.findByText('R-111')).toBeInTheDocument()
    expect(screen.getByText('R-120')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Status:\s*Open\s*110/ }))
    await waitFor(() => expect(screen.queryByText('R-1')).toBeNull())
    expect(screen.getByText('R-120')).toBeInTheDocument()
  })

  it('past the limit it says more groups are not shown and to narrow the filter', async () => {
    const list = vi.fn(async (spec: QuerySpec) => ({ items: spec.within ? all.slice(0, 1) : [], total: 120,
      ...(spec.group?.length && !spec.within ? { groups: [{ key: ['Open'], count: 110 }], groups_truncated: true } : {}) }))
    const resource = { basePath: '/things', list,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [field('code', false), field('status', true)], views: [] }) }
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ViewsProvider client={grouped}>
      <ListPage<Row> resource={resource} columns={columns} title="Things" />
    </ViewsProvider></QueryClientProvider>)
    expect(await screen.findByText(/More groups not shown .* narrow the filter/)).toBeInTheDocument()
  })
})
