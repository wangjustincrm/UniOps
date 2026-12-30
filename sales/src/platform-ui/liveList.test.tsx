import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ListPage, ViewsProvider, type ColumnDef } from './index'
import type { ListMeta, LiveSettings } from './resource/listMeta'
import type { ViewsClient } from './resource/viewsApi'

// A list follows its rows in progress, as its table settings say: it reads itself again quietly while some are on
// screen, says so in its status row, stops once they are done — or once nothing has changed for the quiet minutes,
// then "Still in progress · Refresh" starts it again. A page's own refetchInterval wins.

type Row = { id: number; code: string; status: string; version: number }
const views: ViewsClient = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }, { accessorKey: 'status', header: 'Status' }]
const LIVE: LiveSettings = { in_progress: [{ field: 'status', op: 'in', value: ['Queued'] }], every_seconds: 5, stop_after_quiet_minutes: 3 }
const metaWith = (live: LiveSettings | null): ListMeta => ({ version: 1, searchable: true, default_sort: [], fields: [],
  views: [{ key: 'all', name: 'All', state: { version: 1 } }], table_settings: { schema: 1, live } })
const status = () => document.querySelector('[data-status-bar] [data-tone]')
const at = (ms: number) => act(async () => { vi.advanceTimersByTime(ms) })

function mount(list: () => Promise<{ items: Row[]; total: number }>, live: LiveSettings | null = LIVE, refetchInterval?: (rows: Row[]) => number | false) {
  const fn = vi.fn(list)
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={qc}><ViewsProvider client={views}>
    <ListPage<Row> resource={{ basePath: `/live${Math.random()}`, meta: async () => metaWith(live), list: fn }} title="Things" columns={columns}
      refetchInterval={refetchInterval} />
  </ViewsProvider></QueryClientProvider>)
  return fn
}

afterEach(() => { vi.useRealTimers() })

describe('a list following its rows in progress', () => {
  it('polls while a row is in progress, says so, and stops when it is done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let n = 0
    const list = mount(async () => ({ items: [{ id: 1, code: 'IN-1', status: n++ < 2 ? 'Queued' : 'Sent', version: n < 3 ? 1 : 2 }], total: 1 }))
    await screen.findByText('IN-1')
    await waitFor(() => expect(status()).toHaveTextContent('1 in progress · refreshing'))
    await at(5_500)
    await at(5_500)
    await screen.findByText('Sent')                                    // read again without a reload
    const done = list.mock.calls.length
    await waitFor(() => expect(status()?.textContent ?? '').not.toContain('in progress'))
    await at(30_000)
    expect(list.mock.calls.length).toBe(done)                          // nothing in progress: no more polling
  })

  it('stops after the quiet minutes and says "Still in progress"; Refresh starts it again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const list = mount(async () => ({ items: [{ id: 1, code: 'IN-1', status: 'Queued', version: 1 }], total: 1 }))
    await screen.findByText('IN-1')
    for (let i = 0; i < 40; i++) await at(5_000)                       // 3 minutes and more of nothing changing
    await waitFor(() => expect(status()).toHaveTextContent('Still in progress'))
    const quiet = list.mock.calls.length
    await at(60_000)
    expect(list.mock.calls.length).toBe(quiet)
    fireEvent.click(within(status() as HTMLElement).getByRole('button', { name: 'Refresh' }))
    await waitFor(() => expect(list.mock.calls.length).toBe(quiet + 1))
    await at(5_500)
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(quiet + 1))  // followed again
  })

  it("a page's own refetchInterval wins", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const own = vi.fn(() => false as const)
    const list = mount(async () => ({ items: [{ id: 1, code: 'IN-1', status: 'Queued', version: 1 }], total: 1 }), LIVE, own)
    await screen.findByText('IN-1')
    await at(30_000)
    expect(own).toHaveBeenCalled()
    expect(list).toHaveBeenCalledTimes(1)
    expect(status()?.textContent ?? '').not.toContain('in progress')
  })

  it('a list with nothing live does not poll', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const list = mount(async () => ({ items: [{ id: 1, code: 'IN-1', status: 'Queued', version: 1 }], total: 1 }), null)
    await screen.findByText('IN-1')
    await at(30_000)
    expect(list).toHaveBeenCalledTimes(1)
  })
})
