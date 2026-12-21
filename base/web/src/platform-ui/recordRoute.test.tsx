import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, PermissionProvider, ViewsProvider, defineActions, type ColumnDef, type FieldSpec, type ListMeta } from './index'
import { RecordRouteProvider } from './shell/RecordRouteProvider'
import type { ResourceClient } from './resource/ResourceClient'

// UX round 4 M2: a list's open record is in the address (/contacts/:id): a reload (a fresh render at the address)
// reopens it, opening / next / closing change it, and an id one cannot read says "Not found, or you cannot see this".

type Rec = { id: number; name: string; version: number }
const ROWS: Rec[] = [{ id: 1, name: 'Ann', version: 1 }, { id: 2, name: 'Bea', version: 1 }]
const columns: ColumnDef<Rec, unknown>[] = [{ accessorKey: 'name', header: 'Name' }]
const fields: FieldSpec[] = [{ name: 'name', label: 'Name', required: true }]
const schema = z.object({ name: z.string() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const meta: ListMeta = { version: 1, searchable: true, default_sort: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
  fields: [{ name: 'name', label: 'Name', type: 'text', enum_values: [], filterable: true, sortable: true, groupable: false, operators: ['contains'], in_row: true }] as unknown as ListMeta['fields'] }

function Where() { const l = useLocation(); return <p data-testid="where">{l.pathname}{l.search}</p> }

function at(path: string, inAddress = true) {
  const get = vi.fn(async (id: number) => { const r = ROWS.find((x) => x.id === id); if (!r) throw new Error('404'); return r })
  const client = { basePath: `/rr-${Math.random()}`, list: async () => ({ items: ROWS, total: 2 }), exportPath: () => '',
    meta: async () => meta, allowed: async () => ({ write: { allowed: true, code: null, reason: null } }), get,
    update: vi.fn(), create: vi.fn() } as unknown as ResourceClient<Rec, Rec, Rec>
  const page = <CrudPage<Rec, Rec, Rec> title="Contacts" singular="contact" client={client} columns={columns} writePermission="w"
    createSchema={schema} updateSchema={schema} fields={fields} emptyValues={{ name: '' }} toFormValues={(r) => ({ ...r })} recordTitle={(r) => r.name} />
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ViewsProvider client={views}><PermissionProvider can={() => true}>
      <MemoryRouter initialEntries={[path]}>
        <Routes><Route path="/contacts/:id?" element={inAddress
          ? <RecordRouteProvider route={{ base: '/contacts', param: 'id' }}>{page}</RecordRouteProvider> : page} /></Routes>
        <Where />
      </MemoryRouter>
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
  return get
}
const where = () => screen.getByTestId('where').textContent

describe('the open record in the address (UX round 4 M2)', () => {
  it('an address with an id opens that record (a reload): its sheet, the list behind it', async () => {
    at('/contacts/2')
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByRole('textbox', { name: 'Name' })).toHaveValue('Bea')
  })

  it('opening a row, next and closing change the address; the list address has no record open', async () => {
    at('/contacts')
    fireEvent.click(await screen.findByText('Ann'))
    await screen.findByRole('dialog')
    expect(where()).toBe('/contacts/1')
    fireEvent.click(screen.getByRole('button', { name: /next/i }))
    await waitFor(() => expect(where()).toBe('/contacts/2'))
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
    await waitFor(() => expect(where()).toBe('/contacts'))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('deny: an id one cannot read (missing or hidden: the one 404) says so, never the list as if nothing happened', async () => {
    const get = at('/contacts/999')
    expect(await screen.findByText('Not found, or you cannot see this')).toBeInTheDocument()
    expect(get).toHaveBeenCalledWith(999)
    expect(screen.queryByRole('dialog')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Back to Contacts' }))
    await waitFor(() => expect(where()).toBe('/contacts'))
    expect(await screen.findByText('Ann')).toBeInTheDocument()                              // admit: the list again
  })

  it('admit: without a record route a click opens the sheet and the address stays', async () => {
    at('/contacts', false)
    fireEvent.click(await screen.findByText('Ann'))
    await screen.findByRole('dialog')
    expect(where()).toBe('/contacts')
  })
})

describe('a CrudPage with a bulk action (UX round 4 M6)', () => {
  const ACTIONS = defineActions<Rec>([{ id: 'set_city', label: 'Set city', permission: 'w', scope: 'group', placement: ['bulk'],
    will: (n) => `${n} will`, done: (n) => `${n} done` }])
  function bulk(can: boolean) {
    const client = { basePath: `/bk-${Math.random()}`, list: async () => ({ items: ROWS, total: 2 }), exportPath: () => '',
      meta: async () => meta, allowed: async () => ({ write: { allowed: true, code: null, reason: null } }) } as unknown as ResourceClient<Rec, Rec, Rec>
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ViewsProvider client={views}><PermissionProvider can={() => can}><MemoryRouter>
        <CrudPage<Rec, Rec, Rec> title="Contacts" client={client} columns={columns} writePermission="w" actions={ACTIONS}
          createSchema={schema} updateSchema={schema} fields={fields} emptyValues={{ name: '' }} toFormValues={(r) => ({ ...r })} recordTitle={(r) => r.name} />
      </MemoryRouter></PermissionProvider></ViewsProvider></QueryClientProvider>)
  }
  it('rows can be chosen, each named, by whoever holds the action', async () => {
    bulk(true)
    expect(await screen.findByRole('checkbox', { name: 'Select Ann' })).toBeInTheDocument()   // admit
  })
  it('deny: without its key no selection at all', async () => {
    bulk(false)
    await screen.findByText('Ann')
    expect(screen.queryByRole('checkbox', { name: /^Select/ })).toBeNull()
  })
})

describe('an open record that is not on the page of the list', () => {
  it('is read by itself when what is on screen is read again, and only then', async () => {
    let far: Rec = { id: 9, name: 'Zoe', version: 1 }
    const get = vi.fn(async () => far)
    const client = { basePath: '/rr-far', list: async () => ({ items: ROWS, total: 9 }), exportPath: () => '', meta: async () => meta, get,
      allowed: async () => ({ write: { allowed: true, code: null, reason: null } }) } as unknown as ResourceClient<Rec, Rec, Rec>
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <MemoryRouter initialEntries={['/contacts/9']}><Routes><Route path="/contacts/:id?" element={
        <RecordRouteProvider route={{ base: '/contacts', param: 'id' }}>
          <CrudPage<Rec, Rec, Rec> title="Contacts" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
            fields={fields} emptyValues={{ name: '' }} toFormValues={(r) => ({ ...r })} recordTitle={(r) => r.name} />
        </RecordRouteProvider>} /></Routes></MemoryRouter>
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    expect(await screen.findByRole('dialog', { name: /Zoe/ })).toBeInTheDocument()
    expect(get).toHaveBeenCalledTimes(1)                                                     // opened: read once
    far = { id: 9, name: 'Zoe Moved', version: 2 }
    await qc.invalidateQueries()                                                             // an action ran
    expect(await screen.findByRole('dialog', { name: /Zoe Moved/ })).toBeInTheDocument()
    expect(get).toHaveBeenCalledTimes(2)
  })
})
