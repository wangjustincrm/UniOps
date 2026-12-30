import { describe, it, expect, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider, QueryObserver, useQuery } from '@tanstack/react-query'
import { TabStoreProvider } from './TabStoreContext'
import { createTabClient, TabQueryScope, TabStrip, withTabRefresh } from './TabQueryScope'
import type { RouteDef } from './types'

// ISS-0131 / ISS-0299: a tab's Refresh re-reads the queries that tab asked
// for, and only those; the data itself stays in the one shared cache.
describe('createTabClient', () => {
  it('refreshes only the queries observed through the tab client', async () => {
    const root = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { client, refresh } = createTabClient(root)
    const fetchMine = vi.fn(async () => 'mine')
    const fetchOther = vi.fn(async () => 'other')

    const mine = new QueryObserver(client, { queryKey: ['mine'], queryFn: fetchMine })
    const other = new QueryObserver(root, { queryKey: ['other'], queryFn: fetchOther })
    const un1 = mine.subscribe(() => {})
    const un2 = other.subscribe(() => {})
    await vi.waitFor(() => expect(root.getQueryData(['mine'])).toBe('mine'))
    await vi.waitFor(() => expect(root.getQueryData(['other'])).toBe('other'))
    expect(fetchMine).toHaveBeenCalledTimes(1)

    await refresh()
    expect(fetchMine).toHaveBeenCalledTimes(2)
    expect(fetchOther).toHaveBeenCalledTimes(1)

    // onlyStale (tab return) skips a query that is still fresh.
    const fresh = new QueryObserver(client, { queryKey: ['fresh'], queryFn: fetchMine, staleTime: 60_000 })
    const un3 = fresh.subscribe(() => {})
    await vi.waitFor(() => expect(root.getQueryData(['fresh'])).toBe('mine'))
    const before = fetchMine.mock.calls.length
    await refresh({ onlyStale: true })
    expect(fetchMine.mock.calls.length).toBe(before + 1) // ['mine'] only, not ['fresh']

    un1(); un2(); un3()
  })
})

describe('withTabRefresh', () => {
  it('wraps only the listed routes, leaving forms as they are', () => {
    const list = <p>list</p>
    const form = <p>form</p>
    const routes: RouteDef[] = [{ path: '/things', element: list }, { path: '/things/new', element: form }]
    const out = withTabRefresh(routes, ['/things'])
    expect((out[0].element as { type: unknown }).type).toBe(TabQueryScope)
    expect(out[1].element).toBe(form)
    expect(out.map((r) => r.path)).toEqual(['/things', '/things/new'])
  })
})

// The strip shows the Refresh button only while the active tab is a refreshable one.
describe('TabStrip', () => {
  function Things({ fetcher }: { fetcher: () => Promise<string> }) {
    const q = useQuery({ queryKey: ['things'], queryFn: fetcher })
    return <p>{q.data ?? '…'}</p>
  }

  function setup(path: string, refreshable: boolean) {
    const fetcher = vi.fn(async () => 'loaded')
    const routes: RouteDef[] = [{ path, element: <Things fetcher={fetcher} />, tab: { title: 'Things', keyStrategy: 'static' } }]
    const page = refreshable ? withTabRefresh(routes, [path])[0].element : routes[0].element
    const root = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const tab = { key: path, title: 'Things', kind: 'page' as const, path, pinned: true, closable: false }
    render(
      <QueryClientProvider client={root}>
        <TabStoreProvider options={{ initialTabs: [tab] }}>
          <MemoryRouter initialEntries={[path]}>
            <TabStrip />
            {page}
          </MemoryRouter>
        </TabStoreProvider>
      </QueryClientProvider>,
    )
    return fetcher
  }

  it('offers Refresh on a refreshable tab and re-reads its data', async () => {
    const fetcher = setup('/things', true)
    await waitFor(() => expect(screen.getByText('loaded')).toBeTruthy())
    const button = await screen.findByRole('button', { name: 'Refresh this tab' })
    await act(async () => { fireEvent.click(button) })
    await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2))
  })

  it('shows no Refresh on a tab that is not refreshable (e.g. a form)', async () => {
    setup('/things/new', false)
    await waitFor(() => expect(screen.getByText('loaded')).toBeTruthy())
    expect(screen.queryByRole('button', { name: 'Refresh this tab' })).toBeNull()
  })
})
