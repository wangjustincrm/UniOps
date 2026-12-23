import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, PermissionProvider, ViewsProvider, type ColumnDef, type FieldSpec } from './index'
import type { ResourceClient } from './resource/ResourceClient'
import { openTab } from './testing'

// CrudPage's own behaviour, on a two-field record: rendering a real page's form
// three times over (open, re-key on the new version, save) made this test
// depend on the machine's load (2026-11-04), and it is not about that page.

type Rec = { id: number; name: string; terms: string | null; version: number }
const rec: Rec = { id: 1, name: 'A', terms: null, version: 2 }
const columns: ColumnDef<Rec, unknown>[] = [{ accessorKey: 'name', header: 'Name' }]
const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }, { name: 'terms', label: 'Terms' }]
const schema = z.object({ name: z.string(), terms: z.string().nullable().optional() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }

describe('CrudPage keeps the open record current', () => {
  it('a save after the record changed underneath uses its current version', async () => {
    const list = vi.fn(async () => ({ items: [rec], total: 1 }))
    const update = vi.fn(async () => ({ ...rec, name: 'X', version: 4 }))
    const client = { basePath: '/crud', list, update, exportPath: () => '',
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
        fields={fields} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    list.mockResolvedValue({ items: [{ ...rec, version: 3, terms: 'Net 30' }], total: 1 })
    await qc.invalidateQueries()
    await waitFor(() => expect(within(sheet).getByLabelText('Terms')).toHaveValue('Net 30'))
    fireEvent.change(within(sheet).getByLabelText('Name'), { target: { value: 'X' } })
    fireEvent.click(within(sheet).getByText('Save'))
    await waitFor(() => expect(update).toHaveBeenCalledWith(1, { name: 'X' }, 3))
  })

  it('a save keeps the record open, says Saved and shows what was saved (no page refresh)', async () => {
    let saved = rec
    const list = vi.fn(async () => ({ items: [saved], total: 1 }))
    const update = vi.fn(async (_id: number, data: Partial<Rec>) => { saved = { ...saved, ...data, version: saved.version + 1 }; return saved })
    const client = { basePath: '/crud2', list, update, exportPath: () => '',
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
        fields={fields} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    fireEvent.change(within(sheet).getByLabelText('Terms'), { target: { value: 'Net 45' } })
    fireEvent.click(within(sheet).getByText('Save'))
    await waitFor(() => expect(update).toHaveBeenCalledWith(1, { terms: 'Net 45' }, 2))
    expect(await within(sheet).findByText('Saved')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBe(sheet)                                           // still open
    await waitFor(() => expect(within(sheet).getByLabelText('Terms')).toHaveValue('Net 45'))  // the saved value
    await waitFor(() => expect(screen.getAllByText('A').length).toBeGreaterThan(0))
  })
})

describe("a record's History", () => {
  it.each([{ kept: true }, { kept: false }, { kept: undefined }])('comes last where the server offers it, not where it does not or is older ($kept)', async ({ kept }: { kept?: boolean }) => {
    const history = vi.fn(async () => [{ id: 1, at: '2026-11-24T12:00:00Z', user_name: 'Op', action: 'update' as const, before: { name: 'A' }, after: { name: 'B' }, reason: 'why' }])
    const client = { basePath: `/crud-h-${kept}`, list: async () => ({ items: [rec], total: 1 }), history,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [],
        ...(kept === undefined ? {} : { capabilities: { export: null, suggest: false, history: kept, actions: [] } }) }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    render(<QueryClientProvider client={new QueryClient()}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
        fields={fields} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })}
        detailTabs={(_r, details) => [details, { id: 'own', label: 'Own', render: () => 'x' }]} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    const tabs = () => within(sheet).getAllByRole('tab').map((t) => t.textContent)
    await waitFor(() => expect(tabs()).toEqual(kept ? ['Details', 'Own', 'History'] : ['Details', 'Own']))
    expect(history).not.toHaveBeenCalled()  // read when the tab opens
    if (!kept) return
    await openTab(sheet, 'History')
    expect(await within(sheet).findByText(/why/)).toBeInTheDocument()
    expect(history).toHaveBeenCalledWith(rec.id)
  })
})

describe("a record's History in words", () => {
  it('a field with labelled values (/meta enum_labels, the form\'s options) says them; another field as stored', async () => {
    const history = vi.fn(async () => [{ id: 1, at: '2026-11-24T12:00:00Z', user_name: 'Op', action: 'update' as const,
      before: { stage: 'new', terms: 'n30', name: 'A' }, after: { stage: 'won', terms: 'n60', name: 'B' }, reason: null }])
    const client = { basePath: '/crud-hv', list: async () => ({ items: [rec], total: 1 }), history,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], views: [],
        fields: [{ name: 'stage', label: 'Stage', type: 'enum', enum_values: ['new', 'won'], enum_labels: { new: 'New', won: 'Won' }, filterable: true, sortable: true, groupable: false, operators: [] }],
        capabilities: { export: null, suggest: false, history: true, actions: [] } }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    const withTerms: FieldSpec[] = [{ name: 'name', label: 'Name' }, { name: 'terms', label: 'Terms', type: 'select', options: [{ value: 'n30', label: 'Net 30' }, { value: 'n60', label: 'Net 60' }] }]
    render(<QueryClientProvider client={new QueryClient()}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
        fields={withTerms} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    await waitFor(() => expect(within(sheet).getAllByRole('tab').map((t) => t.textContent)).toContain('History'))
    await openTab(sheet, 'History')
    const line = async (k: string) => (await within(sheet).findByText(k)).parentElement!.textContent
    expect(await line('stage')).toBe('stage: New → Won')
    expect(await line('terms')).toBe('terms: Net 30 → Net 60')
    expect(await line('name')).toBe('name: A → B')
  })
})

describe("a record's Files", () => {
  const CAP = { allowed: true, download: true, max_bytes: 100, max_record_bytes: 1000, max_count: 5, types: [{ label: 'PDF', extensions: ['pdf'] }] }
  it.each([{ cap: CAP }, { cap: null }])('come before History where the server offers them to this person, not where it does not ($cap)', async ({ cap }) => {
    const list = vi.fn(async () => [{ id: 3, name: 'terms.pdf', note: null, size: 9, media_type: 'application/pdf', created_at: '2026-12-23T12:00:00Z', created_by_name: 'Op' }])
    const client = { basePath: `/crud-f-${!!cap}`, list: async () => ({ items: [rec], total: 1 }), history: async () => [],
      allowed: async () => ({ write: { allowed: true, code: null, reason: null }, files: { allowed: false, code: 'data_rule.write_denied', reason: 'Outside your rules.' } }),
      files: { basePath: '/crud-f', list, upload: vi.fn(), content: vi.fn(), replace: vi.fn(), remove: vi.fn() },
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [],
        capabilities: { export: null, suggest: false, history: true, actions: [], attachments: cap } }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    render(<QueryClientProvider client={new QueryClient()}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
        fields={fields} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    const tabs = () => within(sheet).getAllByRole('tab').map((t) => t.textContent)
    await waitFor(() => expect(tabs()).toEqual(cap ? ['Details', 'Files', 'History'] : ['Details', 'History']))
    if (!cap) return expect(list).not.toHaveBeenCalled()
    await openTab(sheet, 'Files')
    expect(await within(sheet).findByText('terms.pdf')).toBeInTheDocument()
    expect(within(sheet).getByText('Outside your rules.')).toBeInTheDocument()  // the record's own answer: no change
    expect(within(sheet).queryByText('Attach a file')).toBeNull()
  })
})

describe('CrudPage recordMore (P1.2 slice 4: "Who can see this?")', () => {
  it("the page's own items join the record's ⋯, each behind its permission", async () => {
    const pick = vi.fn()
    const client = { basePath: '/crud3', list: async () => ({ items: [rec], total: 1 }), exportPath: () => '',
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    const page = (can: (k: string) => boolean) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <ViewsProvider client={views}><PermissionProvider can={can}>
        <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema} updateSchema={schema}
          fields={fields} emptyValues={{ name: '', terms: '' }} toFormValues={(r) => ({ ...r })}
          recordMore={(r) => [{ label: 'Who can see this?…', permission: 'identity.data_rules.read', onSelect: () => pick(r.id) }]} />
      </PermissionProvider></ViewsProvider></QueryClientProvider>)
    const { unmount } = page(() => true)
    fireEvent.click(await screen.findByText('A'))
    fireEvent.keyDown(within(await screen.findByRole('dialog')).getByRole('button', { name: 'More actions' }), { key: 'Enter' })
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Who can see this?…' }))       // admit
    expect(pick).toHaveBeenCalledWith(1)
    unmount()
    page((k) => k !== 'identity.data_rules.read')
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    const more = within(sheet).queryByRole('button', { name: 'More actions' })
    if (more) fireEvent.keyDown(more, { key: 'Enter' })
    await waitFor(() => expect(screen.queryByRole('menuitem', { name: 'Who can see this?…' })).toBeNull())  // deny
  })
})
