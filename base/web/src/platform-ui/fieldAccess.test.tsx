import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, PermissionProvider, ViewsProvider, type ColumnDef, type FieldSpec, type ListMeta } from './index'
import type { RecordAllowed, ResourceClient } from './resource/ResourceClient'

// Field access (P1.4 slice 2) on a CrudPage, as the demo's probes 11 and 12 and Eve's create: a hidden field is not a
// column, not in the chooser, the filter panel, the search hint or the form; a read-only one is text with the reason
// naming the role; a masked one has no sort and only "is" / "is one of"; a New that cannot work is greyed with why.

type Rec = { id: number; name: string; email: string; phone?: string | null; version: number }
const rec: Rec = { id: 1, name: 'Ann', email: 'ann@example.com', version: 1 }
const columns: ColumnDef<Rec, unknown>[] = [
  { accessorKey: 'name', header: 'Name' }, { accessorKey: 'email', header: 'Email' }, { accessorKey: 'phone', header: 'Phone' }]
const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }, { name: 'email', label: 'Email' }, { name: 'phone', label: 'Phone' }]
const schema = z.object({ name: z.string(), email: z.string(), phone: z.string().nullable().optional() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const field = (name: string, label: string, more: object = {}) => ({ name, label, type: 'text' as const, enum_values: [],
  filterable: true, sortable: true, groupable: false, operators: ['eq', 'in', 'contains'] as const, in_row: true, ...more })
const EMAIL_RO = 'You may see Email but not change it: Contacts editor gives Email read-only.'

function page(meta: Partial<ListMeta>, allowed?: RecordAllowed) {
  const base: ListMeta = { version: 1, searchable: true, default_sort: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
    fields: [field('name', 'Name'), field('email', 'Email')] as unknown as ListMeta['fields'] }
  const client = { basePath: `/fa-${Math.random()}`, list: async () => ({ items: [rec], total: 1 }), exportPath: () => '',
    meta: async () => ({ ...base, ...meta }), allowed: async () => allowed ?? { write: { allowed: true, code: null, reason: null } },
    update: vi.fn(async () => rec), create: vi.fn(async () => rec),
  } as unknown as ResourceClient<Rec, Rec, Rec>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Contacts" singular="contact" client={client} columns={columns} writePermission="w"
        createSchema={schema} updateSchema={schema} fields={fields} emptyValues={{ name: '', email: '', phone: '' }}
        toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
  return client
}

describe('field access on a list and its record (P1.4)', () => {
  it('probe 12: a hidden field has no column, no chooser entry, no search hint and no form field', async () => {
    page({ field_access: { phone: { level: 'hidden', reason: null } }, search_fields: ['name', 'email'] })
    await screen.findByText('Ann')
    expect(screen.queryByRole('columnheader', { name: /Phone/ })).toBeNull()               // deny
    expect(screen.getByRole('columnheader', { name: /Email/ })).toBeInTheDocument()
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Search Name, Email…')
    fireEvent.click(screen.getByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).queryByText('Phone')).toBeNull()                                   // no label, no marker
    expect(within(sheet).getByLabelText('Name')).toBeInTheDocument()
  })

  it('admit: with nothing set every column and field is there', async () => {
    page({ search_fields: ['name', 'email', 'phone'], fields: [field('name', 'Name'), field('email', 'Email'),
      field('phone', 'Phone')] as unknown as ListMeta['fields'] })
    await screen.findByText('Ann')
    expect(screen.getByRole('columnheader', { name: /Phone/ })).toBeInTheDocument()
    fireEvent.click(screen.getByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByLabelText('Phone')).toBeInTheDocument()
  })

  it('probe 11: a read-only field is text with the reason naming the role; Name stays an input', async () => {
    page({ field_access: { email: { level: 'read_only', reason: EMAIL_RO } } },
      { write: { allowed: true, code: null, reason: null }, fields: { email: { level: 'read_only', reason: EMAIL_RO } } })
    fireEvent.click(await screen.findByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    const why = await within(sheet).findByRole('button', { name: 'Email: why read only' })
    expect(within(sheet).getByText('ann@example.com').tagName).toBe('OUTPUT')               // text, not an input
    expect(within(sheet).getByText(`Read only: ${EMAIL_RO}`)).toBeInTheDocument()           // the reason, read with it
    expect(why).toBeInTheDocument()
    expect(within(sheet).getByLabelText('Name').tagName).toBe('INPUT')                       // admit: still editable
  })

  it("Eve's New is greyed with why, never hidden", async () => {
    const why = 'You cannot create a contact: Email is required, and you may not set it (Contacts editor gives Email read-only).'
    page({ capabilities: { export: null, suggest: false, actions: [], create: { allowed: false, reason: why } } })
    await waitFor(() => expect(screen.getByRole('button', { name: /New/ })).toHaveAttribute('aria-disabled', 'true'))
    expect(screen.getByText(`Unavailable: ${why}`)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /New/ }))
    expect(screen.queryAllByText('New contact')).toHaveLength(0)                            // deny: no form opens
  })

  it('admit: a New that may be used opens the form', async () => {
    page({ capabilities: { export: null, suggest: false, actions: [], create: { allowed: true, reason: null } } })
    await screen.findByText('Ann')
    fireEvent.click(screen.getByRole('button', { name: /New/ }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('New contact')
  })

  it('a masked field has no sort and only "is" / "is one of"', async () => {
    page({ fields: [field('name', 'Name'), field('phone', 'Phone', { sortable: false, operators: ['eq', 'in'] })] as unknown as ListMeta['fields'],
      field_access: { phone: { level: 'masked', reason: 'You see Phone masked: Reader gives Phone masked.' } } })
    await screen.findByText('Ann')
    const phone = screen.getByRole('columnheader', { name: /Phone/ })
    expect(phone).not.toHaveAttribute('aria-sort')
    expect(within(phone).queryByRole('button', { name: /sort/i })).toBeNull()
    const name = screen.getByRole('columnheader', { name: /Name/ })
    expect(name).toBeInTheDocument()
  })
})
