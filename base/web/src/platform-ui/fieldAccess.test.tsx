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
const fields: FieldSpec[] = [{ name: 'name', label: 'Name', required: true }, { name: 'email', label: 'Email' }, { name: 'phone', label: 'Phone' }]
const schema = z.object({ name: z.string(), email: z.string(), phone: z.string().nullable().optional() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const field = (name: string, label: string, more: object = {}) => ({ name, label, type: 'text' as const, enum_values: [],
  filterable: true, sortable: true, groupable: false, operators: ['eq', 'in', 'contains'] as const, in_row: true, ...more })
const EMAIL_RO = 'You may see Email but not change it: Contacts editor gives Email read-only.'

function page(meta: Partial<ListMeta>, allowed?: RecordAllowed, opts: { can?: boolean; csvImport?: boolean } = {}) {
  const base: ListMeta = { version: 1, searchable: true, default_sort: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
    fields: [field('name', 'Name'), field('email', 'Email')] as unknown as ListMeta['fields'] }
  const client = { basePath: `/fa-${Math.random()}`, list: async () => ({ items: [rec], total: 1 }), exportPath: () => '',
    meta: async () => ({ ...base, ...meta }), allowed: async () => allowed ?? { write: { allowed: true, code: null, reason: null } },
    update: vi.fn(async () => rec), create: vi.fn(async () => rec),
  } as unknown as ResourceClient<Rec, Rec, Rec>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ViewsProvider client={views}><PermissionProvider can={() => opts.can ?? true}>
      <CrudPage<Rec, Rec, Rec> title="Contacts" singular="contact" client={client} columns={columns} writePermission="w"
        csvImport={opts.csvImport} createSchema={schema} updateSchema={schema} fields={fields} emptyValues={{ name: '', email: '', phone: '' }}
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
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Search Name or Email…')
    fireEvent.click(screen.getByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).queryByText('Phone')).toBeNull()                                   // no label, no marker
    expect(within(sheet).getByLabelText(/^Name/)).toBeInTheDocument()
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
    expect(within(sheet).getByLabelText(/^Name/).tagName).toBe('INPUT')                       // admit: still editable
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

// UX round 3: what an everyday user reads on a record and on the list's tools
describe('UX round 3 on a CrudPage', () => {
  it('L1: no required asterisk on a read-only record; an editable one keeps it', async () => {
    page({}, { write: { allowed: false, code: 'data_rule.write_denied', reason: 'You can only edit active contacts, and this one is not active.' } })
    fireEvent.click(await screen.findByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    await within(sheet).findByText(/You can only edit active contacts/)
    expect(within(sheet).queryByText('*')).toBeNull()                                         // deny: read-only
    expect(within(sheet).queryByRole('textbox', { name: 'Name' })?.getAttribute('aria-required') ?? null).toBeNull()
  })
  it('L1 admit: an editable record marks its required field', async () => {
    page({})
    fireEvent.click(await screen.findByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    // the "*" is seen, the control says required (UX round 4 L4: no "Namerequired")
    expect(await within(sheet).findByRole('textbox', { name: 'Name' })).toHaveAttribute('aria-required', 'true')
    expect(within(sheet).getByText('*')).toHaveAttribute('aria-hidden', 'true')
  })

  it('L2: without the write key the record says why in one line, as a refused record does', async () => {
    page({}, undefined, { can: false })
    fireEvent.click(await screen.findByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    expect(within(sheet).getByText('Your role lets you view contacts, not change them.')).toBeInTheDocument()  // deny
  })
  it('L2 admit: with the key and nothing refused, no such line', async () => {
    page({})
    fireEvent.click(await screen.findByText('Ann'))
    const sheet = await screen.findByRole('dialog')
    await within(sheet).findByLabelText(/^Name/)
    expect(within(sheet).queryByText(/Your role lets you view/)).toBeNull()
  })

  it('M1: Import stays (it may change existing records) and says up front what cannot be set, and why', async () => {
    const why = 'You cannot create a contact: Email is required, and you may not set it (Contacts editor gives Email read-only).'
    page({ field_access: { email: { level: 'read_only', reason: EMAIL_RO } },
      capabilities: { export: null, suggest: false, actions: [], create: { allowed: false, reason: why } } }, undefined, { csvImport: true })
    const info = await screen.findByRole('button', { name: 'Import CSV: what you cannot set' })
    expect(screen.getByRole('button', { name: 'Import CSV' })).not.toBeDisabled()
    fireEvent.focus(info)
    expect(await screen.findAllByText('You can update existing contacts. Rows that add a new contact or change Email will be refused (your role gives Email read-only).')).not.toHaveLength(0)
  })
  it('M1 admit: nothing locked, nothing said', async () => {
    page({}, undefined, { csvImport: true })
    await screen.findByRole('button', { name: 'Import CSV' })
    expect(screen.queryByRole('button', { name: 'Import CSV: what you cannot set' })).toBeNull()
  })
})

describe('the search says what it looks in (UX round 4 H1)', () => {
  const metaWith = { search_fields: ['name', 'email'], search_whole: ['email'],
    fields: [field('name', 'Name'), field('email', 'Email'), field('city', 'City')] as unknown as ListMeta['fields'] }
  async function search(text: string) {
    const box = await screen.findByLabelText('Search')
    fireEvent.change(box, { target: { value: text } })
    fireEvent.keyDown(box, { key: 'Enter' })
  }

  it('the chip and the hint name the searched fields; nothing found says what is not searched, with a way to it', async () => {
    const client = page(metaWith)
    await screen.findByText('Ann')
    expect(screen.getByLabelText('Search')).toHaveAttribute('placeholder', 'Search Name or Email (whole value)…')
    ;(client as unknown as { list: unknown }).list = async () => ({ items: [], total: 0 })
    await search('halifax')
    expect(await screen.findByText('Name or Email (whole value) contains "halifax"')).toBeInTheDocument()
    expect(screen.queryByText(/Any field contains/)).toBeNull()                                  // deny: no "any field"
    expect(await screen.findByText('The search does not look in City.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Search a field' }))
    expect(await screen.findByPlaceholderText('Find a field')).toBeInTheDocument()
  })

  it('admit: a list that does not say what it searches keeps "Any field", and no line', async () => {
    const client = page({ fields: metaWith.fields })
    await screen.findByText('Ann')
    ;(client as unknown as { list: unknown }).list = async () => ({ items: [], total: 0 })
    await search('halifax')
    expect(await screen.findByText('Any field contains "halifax"')).toBeInTheDocument()
    expect(screen.queryByText(/The search does not look in/)).toBeNull()
  })
})

describe('an import preview in people\'s words (UX round 4 H2)', () => {
  it('a field\'s error is "Row n: <sentence>"; another kind keeps its column', async () => {
    const client = page({}, undefined, { csvImport: true })
    ;(client as unknown as { importCsv: unknown }).importCsv = async () => ({ ok: false, dry_run: true, written: false, rows: [],
      errors: [{ row: 2, column: 'name', code: 'csv.invalid', message: 'Name is missing' },
        { row: 3, column: 'email', code: 'csv.duplicate_key', message: "'a@b.co' appears twice" }] })
    const file = new File(['x'], 'c.csv', { type: 'text/csv' })
    fireEvent.change(await screen.findByLabelText('CSV file'), { target: { files: [file] } })
    expect(await screen.findByText('Row 2: Name is missing')).toBeInTheDocument()            // no "· name"
    expect(screen.queryByText(/Row 2 · name/)).toBeNull()                                     // deny
    expect(screen.getByText("Row 3 · email: 'a@b.co' appears twice")).toBeInTheDocument()     // admit
  })
})
