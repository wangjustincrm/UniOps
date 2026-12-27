import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { formatDateTime } from './primitives/format'
import { AUDIT_HELP, AuditLogPage, AuditLogSheet, HelpProvider, NoticeScope, PLATFORM_HELP, PermissionProvider, RecordNavContext, ViewsProvider, type AuditChangeEntry, type AuditChangeRow, type AuditLogClient, type AuditLogDetailShape, type RecordNav } from './index'

// The audit log page (audit-log note slices 1–2: the Changes and Requests tabs) and its entries: the Login-as person
// on the row and in the entry, the network zones, the changed record linked only while the reader may open it, a
// deleted one said so, and the changes and fields the reader may not see counted.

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
    wrap(<AuditLogPage client={client} changes={false} />)
    expect(screen.queryByRole('tab', { name: 'Changes' })).toBeNull()  // the Requests tab alone: no tabs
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

  it("shows an action's parameters, unless the server withheld them (then why, and no value)", async () => {
    const action = { id: 1, service_name: 'ContactService', method_name: 'update', parameters: { phone: '555-0100' }, execution_time: ROW.execution_time }
    const actions = async () => {
      const sheet = await screen.findByRole('dialog')
      await act(async () => { fireEvent.mouseDown(await within(sheet).findByRole('tab', { name: /Actions/ })) })
      await act(async () => { fireEvent.click(within(sheet).getByRole('tab', { name: /Actions/ })) })
      return sheet
    }
    const shown = open({ ...DETAIL, actions: [action] })
    let sheet = await actions()
    expect(await within(sheet).findByText('ContactService.update')).toBeInTheDocument()  // admit: a Collapsible
    shown.unmount()
    open({ ...DETAIL, actions: [{ ...action, parameters: null }], parameters_withheld: 'Parameters withheld: you cannot see 1 field.' })
    sheet = await actions()
    expect(await within(sheet).findByText('Parameters withheld: you cannot see 1 field.')).toBeInTheDocument()  // deny
    expect(within(sheet).getByText('ContactService.update')).toBeInTheDocument()
    expect(within(sheet).queryByRole('button', { name: 'ContactService.update' })).toBeNull()  // nothing to open
  })
})

const CHANGE: AuditChangeRow = { id: 11, at: '2026-12-16T15:00:00Z', user_name: 'Ava Admin', impersonator_name: null,
  action: 'update', entity: 'contacts', entity_id: '7', reason: null, audit_log_id: null, record_type: 'contacts.contact',
  record_type_label: 'Contact', record_title: 'Kai Evans', record: { type: 'contacts.contact', key: 7 }, record_state: 'open' }
const ROWS: AuditChangeRow[] = [
  CHANGE,
  { ...CHANGE, id: 12, action: 'delete', entity_id: '9', record_title: '#9', record: null, record_state: 'deleted' },
  { ...CHANGE, id: 13, entity_id: '8', record_title: 'Sami Brooks', record: null, record_state: 'no_access',
    impersonator_name: 'Ivy Impersonator', user_name: 'Cal Clerk' },
]
const ENTRY: AuditChangeEntry = { ...CHANGE, before: { city: 'Toronto' }, after: { city: 'Whitehorse' }, withheld: 1 }
const NAV: RecordNav = { href: (r) => `/contacts/${r.key}`, open: vi.fn(), isOpen: () => false, subscribe: () => () => {} }

function changesClient(change = vi.fn(async () => ENTRY)) {
  const meta = async () => ({ ...META, record_types: [{ entity: 'contacts', label: 'Contact' }, { entity: 'contact_companies', label: 'Company' }] })
  return { client: { changes: { basePath: '/audit-changes', meta, list: async () => ({ items: ROWS, total: 3 }) }, change,
    requests: { basePath: '/audit-logs', meta: async () => META, list: async () => ({ items: [], total: 0 }) }, detail: vi.fn() } as unknown as AuditLogClient, change }
}

describe('AuditLogPage, Changes tab', () => {
  it('links a record only while the reader may open it, and says when it was deleted', async () => {
    wrap(<RecordNavContext.Provider value={NAV}><AuditLogPage client={changesClient().client} /></RecordNavContext.Provider>)
    expect(screen.getByRole('tab', { name: 'Changes' })).toBeInTheDocument()  // both tabs: the reader has both
    expect(screen.getByRole('tab', { name: 'Requests' })).toBeInTheDocument()
    const link = await screen.findByRole('link', { name: 'Kai Evans' })  // admit: open, linked by its title
    expect(link).toHaveAttribute('href', '/contacts/7')
    expect(screen.getByText('Sami Brooks').closest('a')).toBeNull()  // deny: named, not linked
    expect(screen.getByText('#9').closest('a')).toBeNull()
    expect(within(screen.getByText('#9').parentElement!).getByText('Deleted')).toBeInTheDocument()  // gone: said so
    expect(within(screen.getByText('Sami Brooks').parentElement!).queryByText('Deleted')).toBeNull()  // still there
    expect(screen.getByText('Login-as by Ivy Impersonator')).toBeInTheDocument()
  })

  it('opens a change with its values and counts the fields hidden from the reader', async () => {
    const { client, change } = changesClient()
    wrap(<AuditLogPage client={client} requests={false} />)
    expect(screen.queryByRole('tab', { name: 'Requests' })).toBeNull()  // the Changes tab alone
    await act(async () => { fireEvent.click(await screen.findByText('Kai Evans')) })
    await waitFor(() => expect(change).toHaveBeenCalledWith(11))
    const sheet = await screen.findByRole('dialog')
    expect(await within(sheet).findByText('Whitehorse')).toBeInTheDocument()
    expect(within(sheet).getByText('1 field not shown to you.')).toBeInTheDocument()
  })

  it('offers the record types the server names, by their labels', async () => {
    wrap(<AuditLogPage client={changesClient().client} requests={false} />)
    await act(async () => { fireEvent.click(await screen.findByRole('button', { name: /Record type/ })) })
    expect(await screen.findByText('Company')).toBeInTheDocument()
  })

  it('says in plain words why a record is not a link, and keeps "deleted" apart', async () => {
    const entry = { ...ENTRY, ...ROWS[2], before: null, after: { city: 'Laval' }, withheld: 1 }
    const { client } = changesClient(vi.fn(async () => entry))
    wrap(<AuditLogPage client={client} requests={false} />)
    const row = (await screen.findByText('Sami Brooks')).parentElement!
    expect(within(row).getByText('(no access)')).toBeInTheDocument()  // the row: a few words
    expect(within(row).queryByText('Deleted')).toBeNull()
    expect(within(screen.getByText('#9').parentElement!).queryByText('(no access)')).toBeNull()  // deleted: only that
    await act(async () => { fireEvent.click(screen.getByText('Sami Brooks')) })
    const sheet = await screen.findByRole('dialog')
    expect(await within(sheet).findByText('You cannot open this contact (no access to Contact records).')).toBeInTheDocument()
    expect(within(sheet).getByText('1 field not shown to you.')).toBeInTheDocument()
  })

  it('offers Export CSV only to whom the server allows it', async () => {
    const exportCsv = vi.fn(async () => {})
    const make = (allowed: boolean) => {
      const { client } = changesClient()
      const meta = client.changes.meta
      return { ...client, changes: { ...client.changes, exportCsv, meta: async () => ({ ...(await meta()), capabilities: { export: { allowed, computed: [] } } }) } } as unknown as AuditLogClient
    }
    const { unmount } = wrap(<AuditLogPage client={make(false)} requests={false} />)
    await screen.findByText('Kai Evans')
    expect(screen.queryByRole('button', { name: 'Export CSV' })).toBeNull()  // deny
    unmount()
    wrap(<AuditLogPage client={make(true)} requests={false} />)
    await screen.findByText('Kai Evans')
    expect(await screen.findByRole('button', { name: 'Export CSV' })).toBeInTheDocument()  // admit
  })

  it('has its page help where the app gives the texts', async () => {
    wrap(<HelpProvider layers={[PLATFORM_HELP, AUDIT_HELP]}><AuditLogPage client={changesClient().client} /></HelpProvider>)
    expect(await screen.findByRole('button', { name: 'Help: Changes' })).toBeInTheDocument()
    expect(AUDIT_HELP['audit.changes'].body.length).toBeLessThanOrEqual(320)  // read on a phone
    expect(AUDIT_HELP['audit.requests'].body.length).toBeLessThanOrEqual(320)
  })
})

describe('AuditLogPage, Security tab', () => {
  const EVENT = { id: 5, at: '2026-12-16T15:00:00Z', level: 'WARNING', action: 'permission_denied',
    text: 'refused: Ray Reader (ray) needs identity.users.read on /api/v1/identity/users', user_name: 'Ray Reader',
    role: 'ray', permission: 'identity.users.read', route: '/api/v1/identity/users', client_ip: '10.10.1.5',
    correlation_id: 'c-9', detail: { zones: ['intranet'], sessions: 2, override: false } }
  // the action enum and its labels, as /audit-security/meta sends them (uniops_base.audit_log.SECURITY_ACTIONS)
  const ACTION = { name: 'action', label: 'What', type: 'enum', enum_values: ['permission_denied', 'role_retired'],
    enum_labels: { permission_denied: 'Refused', role_retired: 'Role retired' }, filterable: true, sortable: true,
    groupable: true, operators: ['eq', 'in'] }
  const security = (list = vi.fn(async () => ({ items: [EVENT], total: 1 })), fields: unknown[] = [ACTION]) =>
    ({ basePath: '/audit-security', meta: async () => ({ ...META, fields }), list })

  it('shows only with its key: no tab without it', async () => {
    const list = vi.fn(async () => ({ items: [], total: 0 }))
    const client = { requests: { basePath: '/audit-logs', meta: async () => META, list }, security: security() } as unknown as AuditLogClient
    wrap(<AuditLogPage client={client} changes={false} />)  // security defaults to off
    await screen.findByText('Nothing recorded yet')
    expect(screen.queryByRole('tab', { name: 'Security' })).toBeNull()  // deny
    expect(screen.queryByText(/refused: Ray Reader/)).toBeNull()
  })
  it('lists the events in words and opens one with its detail as key / value lines', async () => {
    const client = { security: security() } as unknown as AuditLogClient
    wrap(<AuditLogPage client={client} changes={false} requests={false} security />)  // admit: the Security tab alone
    await act(async () => { fireEvent.click(await screen.findByText(/refused: Ray Reader/)) })
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText('Refused')).toBeInTheDocument()
    expect(within(sheet).getByText('identity.users.read')).toBeInTheDocument()
    expect(within(sheet).getByText('Zones')).toBeInTheDocument()  // a key as a label
    expect(within(sheet).getByText(formatDateTime(EVENT.at))).toBeInTheDocument()  // the time as the list shows it
    expect(within(sheet).getByText('intranet')).toBeInTheDocument()
    expect(within(sheet).getByText('off')).toBeInTheDocument()  // a boolean in words
  })
  it('filters by level, what and person through the list\'s own filters', async () => {
    const list = vi.fn(async () => ({ items: [EVENT], total: 1 }))
    wrap(<AuditLogPage client={{ security: security(list) } as unknown as AuditLogClient} changes={false} requests={false} security />)
    await screen.findByText(/refused: Ray Reader/)
    fireEvent.change(screen.getByLabelText('Person'), { target: { value: 'Ray' } })
    expect(list).toHaveBeenCalledTimes(1)  // typing alone does not reload (nor lose the focus)
    fireEvent.keyDown(screen.getByLabelText('Person'), { key: 'Enter' })
    await waitFor(() => expect(list).toHaveBeenLastCalledWith(expect.objectContaining({
      filters: expect.arrayContaining([{ field: 'user_name', op: 'contains', value: 'Ray' }]) })))
  })
  it("names and offers the server's events, a new one too, with no list of its own", async () => {
    const retired = { ...EVENT, id: 6, level: 'INFO', action: 'role_retired', text: 'Ava retired the role clerk' }
    const list = vi.fn(async () => ({ items: [EVENT, retired], total: 2 }))
    wrap(<AuditLogPage client={{ security: security(list) } as unknown as AuditLogClient} changes={false} requests={false} security />)
    await screen.findByText('Ava retired the role clerk')
    const table = screen.getByRole('table')
    expect(within(table).getByText('Role retired')).toBeInTheDocument()  // the server's label, not a web copy
    expect(within(table).getByText('Refused')).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'What' }).find((b) => b.hasAttribute('aria-haspopup'))!)  // the filter, not the column
    expect(await screen.findByRole('option', { name: /Role retired/ })).toBeInTheDocument()
  })
  it('an event the server gives no label reads as its words', async () => {
    const odd = { ...EVENT, action: 'something_new', text: 'something new happened' }
    wrap(<AuditLogPage client={{ security: security(vi.fn(async () => ({ items: [odd], total: 1 })), []) } as unknown as AuditLogClient}
      changes={false} requests={false} security />)
    await screen.findByText('something new happened')
    const table = screen.getByRole('table')
    expect(within(table).getByText('Something new')).toBeInTheDocument()
    expect(within(table).queryByText('something_new')).toBeNull()
  })
})
