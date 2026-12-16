import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { AuditLogPage, AuditLogSheet, NoticeScope, PermissionProvider, ViewsProvider, type AuditLogClient, type AuditLogDetailShape } from './index'

// The audit log page (audit-log note slice 1, Requests tab) and its entry: the Login-as person on the row and in the
// entry, the network zones, changes named without values, and the changes the reader may not see counted.

const UUID = '6f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f'
const ROW = { id: UUID, kind: 'request', name: null, correlation_id: 'c-1', user_name: 'Cal Clerk',
  impersonator_name: 'Ivy Impersonator', role: 'cal', client_ip: '10.10.1.5', http_method: 'POST', route: '/api/v1/contacts',
  http_status: 201, execution_time: '2026-12-16T15:00:00Z', execution_duration_ms: 12, error_code: null, has_exception: false,
  entity_changes: 2 }
const DETAIL: AuditLogDetailShape = { ...ROW, network_zones: ['intranet'], actions: [], changes: [], changes_hidden: 0 }
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }

function wrap(ui: React.ReactNode) {
  const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ViewsProvider client={views}><PermissionProvider can={() => true}><NoticeScope>{ui}</NoticeScope></PermissionProvider></ViewsProvider>
  </QueryClientProvider>)
}

describe('AuditLogPage', () => {
  it('marks a Login-as row and opens the entry by the log\'s own id', async () => {
    const detail = vi.fn(async () => DETAIL)
    const list = vi.fn(async () => ({ items: [{ ...ROW, uuid: UUID, id: 1 }, { ...ROW, uuid: 'x', id: 2, impersonator_name: null, user_name: 'Ray Reader' }], total: 2 }))
    const client = { requests: { basePath: '/audit-logs', meta: async () => META, list }, detail } as unknown as AuditLogClient
    wrap(<AuditLogPage client={client} />)
    expect(await screen.findByText('Login-as by Ivy Impersonator')).toBeInTheDocument()
    expect(screen.getAllByText(/Login-as by/)).toHaveLength(1)  // only the Login-as row
    await act(async () => { fireEvent.click(screen.getAllByText('POST /api/v1/contacts')[0]) })
    await waitFor(() => expect(detail).toHaveBeenCalledWith(UUID))
  })
})

describe('AuditLogSheet', () => {
  const open = (d: AuditLogDetailShape) => wrap(<AuditLogSheet id={UUID} load={async () => d} open onOpenChange={vi.fn()} />)

  it('says who acted as whom, and from which network zones', async () => {
    open(DETAIL)
    const sheet = await screen.findByRole('dialog')
    await waitFor(() => expect(sheet).toHaveTextContent('Ivy Impersonator acting as Cal Clerk'))
    expect(within(sheet).getByText('Login-as by')).toBeInTheDocument()
    expect(within(sheet).getByText('intranet')).toBeInTheDocument()
  })

  it('names changes without values, and counts the ones you may not see', async () => {
    open({ ...DETAIL, impersonator_name: null, changes: [{ id: 1, at: ROW.execution_time, action: 'create', entity: 'contacts', entity_id: '7' }], changes_hidden: 2 })
    const sheet = await screen.findByRole('dialog')
    await waitFor(() => expect(within(sheet).getByRole('tab', { name: /Entity changes/ })).toBeInTheDocument())
    await act(async () => { fireEvent.mouseDown(within(sheet).getByRole('tab', { name: /Entity changes/ })) })
    await act(async () => { fireEvent.click(within(sheet).getByRole('tab', { name: /Entity changes/ })) })
    expect(await within(sheet).findByText('contacts 7 · create')).toBeInTheDocument()
    expect(within(sheet).queryByRole('button', { name: /contacts 7/ })).toBeNull()  // a line, nothing to open
    expect(within(sheet).getByText('2 changes you may not see.')).toBeInTheDocument()
    expect(within(sheet).queryByText('Login-as by')).toBeNull()  // admit the other way: not a Login-as entry
  })

  it('says nothing changed only when nothing changed at all', async () => {
    open({ ...DETAIL, changes: [], changes_hidden: 1 })
    const sheet = await screen.findByRole('dialog')
    await act(async () => { fireEvent.mouseDown(await within(sheet).findByRole('tab', { name: /Entity changes/ })) })
    await act(async () => { fireEvent.click(within(sheet).getByRole('tab', { name: /Entity changes/ })) })
    expect(await within(sheet).findByText('1 change you may not see.')).toBeInTheDocument()
    expect(within(sheet).queryByText('No record changed.')).toBeNull()
  })
})
