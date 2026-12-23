import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, PermissionProvider, RecordHistory, ViewsProvider, type ColumnDef, type FieldSpec } from './index'
import { ApiError, createHttpClient } from './resource/httpClient'
import { createResourceClient, type ResourceClient } from './resource/ResourceClient'

// "Print / PDF" on a record (docs/design/record-pdf.md §6, §12.6): the record's ⋯ offers it where /meta says the list
// prints, disabled with the reason where the person may not; the PDF comes from a POST (audited, a History line) and
// is shown from a blob in the viewer, never opened from the server's URL; a refusal is said in its words; the History
// says who printed which document, never a value.

type Rec = { id: number; name: string; version: number }
const rec: Rec = { id: 1, name: 'A', version: 2 }
const columns: ColumnDef<Rec, unknown>[] = [{ accessorKey: 'name', header: 'Name' }]
const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }]
const schema = z.object({ name: z.string() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const pdf = () => ({ blob: new Blob(['%PDF-1.4 x'], { type: 'application/pdf' }), name: 'Thing-1-A.pdf', type: 'application/pdf' })

function page(print: { allowed: boolean } | null, printFn?: (id: number) => Promise<unknown>) {
  const client = { basePath: `/pr-${String(print?.allowed)}`, list: async () => ({ items: [rec], total: 1 }), history: async () => [],
    exportPath: () => '', print: printFn,
    meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [],
      capabilities: { export: null, suggest: false, history: true, actions: [],
        print: print && { path: 'print.pdf', media_type: 'application/pdf', ...print } } }),
  } as unknown as ResourceClient<Rec, Rec, Rec>
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={columns} writePermission="w" createSchema={schema}
        updateSchema={schema} fields={fields} emptyValues={{ name: '' }} toFormValues={(r) => ({ ...r })} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
}

async function openMore() {
  fireEvent.click(await screen.findByText('A'))
  const sheet = await screen.findByRole('dialog')
  fireEvent.keyDown(within(sheet).getByRole('button', { name: 'More actions' }), { key: 'Enter' })
  return sheet
}

describe('a record\'s Print / PDF', () => {
  const created: Blob[] = []
  beforeEach(() => {
    created.length = 0
    URL.createObjectURL = vi.fn((b: Blob) => { created.push(b); return `blob:${created.length}` })
    URL.revokeObjectURL = vi.fn()
  })
  afterEach(() => vi.restoreAllMocks())

  it('prints from the ⋯ and shows the PDF from a blob, with Print and Download', async () => {
    const print = vi.fn(async () => pdf())
    page({ allowed: true }, print)
    await openMore()
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Print / PDF…' }))
    expect(await screen.findByTitle('Things #1 (PDF)')).toHaveAttribute('src', 'blob:1')   // a blob, never the URL
    expect(print).toHaveBeenCalledTimes(1)
    expect(print).toHaveBeenCalledWith(1)
    expect(created[0].type).toBe('application/pdf')
    expect(screen.getByRole('button', { name: 'Print' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Download' })).toBeEnabled()
  })

  it('is disabled with the reason where the person may not print', async () => {
    const print = vi.fn(async () => pdf())
    page({ allowed: false }, print)
    await openMore()
    const item = await screen.findByRole('menuitem', { name: /Print \/ PDF…/ })
    expect(item).toHaveAttribute('aria-disabled', 'true')
    expect(document.body.textContent).toContain('Your role does not let you print these.')
    fireEvent.click(item)
    expect(print).not.toHaveBeenCalled()                                                     // deny
  })

  it('is not offered where the list does not print', async () => {
    page(null, vi.fn())
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    await waitFor(() => expect(within(sheet).getByRole('tab', { name: 'History' })).toBeInTheDocument())  // meta read
    const more = within(sheet).queryByRole('button', { name: 'More actions' })
    if (more) fireEvent.keyDown(more, { key: 'Enter' })
    expect(screen.queryByRole('menuitem', { name: /Print/ })).toBeNull()
  })

  it('says a refusal in the server\'s words', async () => {
    const busy = new ApiError('Other documents are being printed now. Try again in a moment.', 503, undefined,
      { error: { code: 'print.busy', message: 'Other documents are being printed now. Try again in a moment.', details: { reason: 'slots' } } })
    page({ allowed: true }, vi.fn(async () => { throw busy }))
    await openMore()
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Print / PDF…' }))
    expect(await screen.findByText(/Could not open the file: Other documents are being printed now/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Download' })).toBeDisabled()
  })
})

describe('the print client', () => {
  afterEach(() => vi.restoreAllMocks())

  it('POSTs with the headers of the moment (the CSRF token) and keeps the server\'s file name', async () => {
    const f = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('%PDF-1.4 x', { status: 200, headers: {
      'Content-Type': 'application/pdf', 'Content-Disposition': 'attachment; filename="Contact-7-Lena_Park.pdf"' } }))
    const http = createHttpClient('/api/v1', { headers: () => ({ 'X-CSRF-Token': 't0k' }) })
    const got = await createResourceClient(http, '/contacts').print!(7)
    const [url, init] = f.mock.calls[0] as [string, RequestInit]
    expect([url, init.method, init.headers]).toEqual(['/api/v1/contacts/7/print.pdf', 'POST', { 'X-CSRF-Token': 't0k' }])
    expect([got.name, got.type]).toEqual(['Contact-7-Lena_Park.pdf', 'application/pdf'])
  })
})

describe('the History of a print', () => {
  it('says who printed which document, never a value', async () => {
    const history = vi.fn(async () => [{ id: 9, at: '2026-12-23T12:00:00Z', user_name: 'Cam Contacts', action: 'print' as const,
      before: null, after: { document: 'Contact' }, reason: null }])
    render(<QueryClientProvider client={new QueryClient()}><RecordHistory resource={{ basePath: '/h', history }} id={1} /></QueryClientProvider>)
    expect(await screen.findByText('Printed: Contact')).toBeInTheDocument()
    expect(screen.getByText(/Cam Contacts/)).toBeInTheDocument()
    expect(screen.queryByText(/→/)).toBeNull()                                               // no before → after
  })
})
