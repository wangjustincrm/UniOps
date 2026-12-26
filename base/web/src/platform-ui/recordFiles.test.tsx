import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createRecordFilesClient, precheckRecordFile, recordFileKind, RecordFilesTab, sizeWords,
  type RecordFileRow, type RecordFilesCapability, type RecordFilesClient } from './index'
import type { HttpClient } from './resource/ResourceClient'

const CAP: RecordFilesCapability = { allowed: true, download: true, max_bytes: 1000, max_record_bytes: 10_000, max_count: 5,
  types: [{ label: 'PDF', extensions: ['pdf'] }, { label: 'text', extensions: ['txt'] }, { label: 'PNG picture', extensions: ['png'] }] }
const row = (id: number, name: string, media_type: string): RecordFileRow => ({ id, name, media_type, note: null, size: 12,
  created_at: '2026-12-23T15:00:00Z', created_by_name: 'Cam Contacts' })

function memory(rows: RecordFileRow[], bytes: Record<number, BlobPart> = {}): RecordFilesClient & { uploaded: File[] } {
  const uploaded: File[] = []
  return {
    basePath: '/contacts', uploaded,
    list: vi.fn(async () => rows),
    upload: vi.fn(async (_id: number, f: File) => { uploaded.push(f); const r = row(99, f.name, 'text/plain'); rows.unshift(r); return r }),
    content: vi.fn(async (_id: number, f: Pick<RecordFileRow, 'id' | 'name' | 'media_type'>) =>
      ({ blob: new Blob([bytes[f.id] ?? '']), name: f.name, type: f.media_type })),
    replace: vi.fn(async () => row(98, 'new.pdf', 'application/pdf')),
    remove: vi.fn(async () => ({ id: 1, removed: true })),
  }
}

function show(client: RecordFilesClient, capability = CAP, change?: { allowed: boolean; reason: string | null }) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <RecordFilesTab client={client} id={7} capability={capability} change={change} />
  </QueryClientProvider>)
}

describe('record files: the client and the kinds', () => {
  it('sends the routes the server has, and types the bytes with the stored media type', async () => {
    const calls: string[] = []
    const http: HttpClient = {
      get: async <T,>(p: string) => { calls.push(`GET ${p}`); return [] as T },
      post: async <T,>(p: string, b?: unknown) => { calls.push(`POST ${p} ${JSON.stringify(b)}`); return {} as T },
      put: async <T,>() => ({} as T),
      upload: async <T,>(p: string, f: FormData) => { calls.push(`UPLOAD ${p} ${[...f.keys()].join(',')}`); return {} as T },
      file: async (p: string) => { calls.push(`FILE ${p}`); return { blob: new Blob(['x']), name: 'a.pdf', type: 'application/octet-stream' } },
    }
    const c = createRecordFilesClient(http, '/contacts/')
    await c.list(7)
    await c.upload(7, new File(['x'], 'a.pdf'), 'n')
    expect((await c.content(7, { id: 3, name: 'a.pdf', media_type: 'application/pdf' })).type).toBe('application/pdf')
    await c.replace(7, 3, new File(['y'], 'b.pdf'), 'why')
    await c.remove(7, 3, 'why')
    expect(calls).toEqual(['GET /contacts/7/files', 'UPLOAD /contacts/7/files file,note', 'FILE /contacts/7/files/3/content',
      'UPLOAD /contacts/7/files/3/replace file,reason', 'POST /contacts/7/files/3/remove {"reason":"why"}'])
  })

  it('draws only a PDF and the pictures a browser shows from a blob; text as text; the rest is downloaded', () => {
    expect(recordFileKind('application/pdf')).toBe('pdf')
    expect(['image/png', 'image/jpeg', 'image/gif', 'image/webp'].map(recordFileKind)).toEqual(['image', 'image', 'image', 'image'])
    expect(['text/plain', 'text/csv', 'application/json', 'application/xml', 'message/rfc822'].map(recordFileKind))
      .toEqual(['text', 'text', 'text', 'text', 'text'])
    // never drawn: what a browser would run or cannot show, whatever the name
    expect(['text/html', 'image/svg+xml', 'application/xhtml+xml', 'image/tiff', 'image/heic', 'application/msword',
      'application/octet-stream'].map(recordFileKind)).toEqual(['other', 'other', 'other', 'other', 'other', 'other', 'other'])
  })

  it('says a file too large, empty or of a refused extension before sending it, and lets a good one through', () => {
    expect(precheckRecordFile({ name: 'big.pdf', size: 2000 }, CAP)).toBe('big.pdf is 2 KB; a file may be at most 1000 bytes.')
    expect(precheckRecordFile({ name: 'e.pdf', size: 0 }, CAP)).toBe('e.pdf is empty.')
    expect(precheckRecordFile({ name: 'setup.exe', size: 10 }, CAP)).toMatch(/^setup.exe: a .exe file cannot be attached/)
    expect(precheckRecordFile({ name: 'ok.pdf', size: 10 }, CAP)).toBeNull()
    expect(sizeWords(31.2 * 1024 * 1024)).toBe('31.2 MB')
  })
})

describe('RecordFilesTab', () => {
  const created: Blob[] = []
  beforeEach(() => {
    created.length = 0
    URL.createObjectURL = vi.fn((b: Blob) => { created.push(b); return `blob:${created.length}` })
    URL.revokeObjectURL = vi.fn()
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows an uploaded .txt holding <script> as text: no script element enters the page', async () => {
    const evil = 'note <script>window.hacked = 1</script> <img src=x onerror="window.hacked=2">'
    const client = memory([row(1, 'notes.txt', 'text/plain')], { 1: evil })
    show(client)
    fireEvent.click(await screen.findByRole('button', { name: 'View notes.txt' }))
    const pre = await screen.findByLabelText('notes.txt contents')
    expect(pre.textContent).toBe(evil)
    expect(document.querySelectorAll('script')).toHaveLength(0)
    expect(document.querySelector('img[src="x"]')).toBeNull()
    expect((window as { hacked?: number }).hacked).toBeUndefined()
  })

  it('draws a PDF and a PNG from a blob of the stored type, never from a server address', async () => {
    const client = memory([row(1, 'scan.pdf', 'application/pdf'), row(2, 'photo.png', 'image/png')], { 1: '%PDF-1.4', 2: 'png' })
    show(client)
    fireEvent.click(await screen.findByRole('button', { name: 'View scan.pdf' }))
    const frame = await screen.findByTitle('scan.pdf')
    expect(frame.getAttribute('src')).toMatch(/^blob:/)
    expect(created.at(-1)?.type).toBe('application/pdf')
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    fireEvent.click(await screen.findByRole('button', { name: 'View photo.png' }))
    const img = await screen.findByAltText('photo.png')
    expect(img.getAttribute('src')).toMatch(/^blob:/)
    expect(created.at(-1)?.type).toBe('image/png')
  })

  const boxWidth = (px: number) => vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    { width: px, height: 600, top: 0, left: 0, right: px, bottom: 600, x: 0, y: 0, toJSON: () => ({}) } as DOMRect)
  const named = () => ({ ...row(1, 'visit-notes.txt', 'text/plain'), note: 'From the site visit' })

  it('at 390 px (a phone, the md sheet) a file is a block: its name whole, its note, size and who, then its buttons', async () => {
    boxWidth(390)
    const { container } = show(memory([named()]))
    const list = await screen.findByRole('list', { name: 'Files' })
    expect(container.querySelector('table')).toBeNull()
    const name = within(list).getByText('visit-notes.txt')
    expect(name.className).toContain('break-words')
    expect(name.className).not.toContain('break-all')            // was "visit-no tes.txt": broken inside the word
    expect(within(list).getByText('From the site visit')).toBeInTheDocument()
    expect(within(list).getByText(/^12 bytes · .* · Cam Contacts$/)).toBeInTheDocument()
    for (const b of ['View visit-notes.txt', 'Download visit-notes.txt', 'Remove…']) expect(within(list).getByRole('button', { name: b })).toBeInTheDocument()
    expect(within(list).getByText('Replace…')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader')).toBeNull()         // no headers to run together ("NoteSize")
  })

  it('wide enough (or not measured) it stays the table, its headers apart and names broken only between words', async () => {
    for (const px of [900, null]) {
      vi.restoreAllMocks()
      if (px) boxWidth(px)
      const { unmount } = show(memory([named()]))
      expect(await screen.findByRole('table')).toBeInTheDocument()
      expect(screen.queryByRole('list', { name: 'Files' })).toBeNull()
      const heads = screen.getAllByRole('columnheader')
      expect(heads.map((h) => h.textContent)).toEqual(['Name', 'Note', 'Size', 'Added', 'Actions'])
      for (const h of heads.slice(0, 4)) expect(h.className).toContain('pr-2')
      expect(screen.getByText('visit-notes.txt').className).not.toContain('break-all')
      expect(screen.getByRole('button', { name: 'Download visit-notes.txt' })).toBeInTheDocument()
      unmount()
    }
  })

  it('offers no View for a file the browser would not draw safely, only Download', async () => {
    show(memory([row(1, 'report.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')]))
    expect(await screen.findByRole('button', { name: 'Download report.docx' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'View report.docx' })).toBeNull()
  })

  it('names only, read only, or changing: as the person may', async () => {
    const masked = show(memory([row(1, 'a.pdf', 'application/pdf')]), { ...CAP, download: false })
    expect(await screen.findByText("Your role shows the names of this record's files, not their contents.")).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Download a.pdf' })).toBeNull()
    masked.unmount()
    const ro = show(memory([row(1, 'a.pdf', 'application/pdf')]), CAP, { allowed: false, reason: 'This contact is disabled.' })
    expect(await screen.findByText('This contact is disabled.')).toBeInTheDocument()
    expect(screen.queryByText('Attach a file')).toBeNull()
    expect(screen.queryByText('Remove…')).toBeNull()
    expect(await screen.findByRole('button', { name: 'Download a.pdf' })).toBeInTheDocument()  // reading stays
    ro.unmount()
    show(memory([row(1, 'a.pdf', 'application/pdf')]), CAP, { allowed: true, reason: null })
    expect(await screen.findByText('Attach a file')).toBeInTheDocument()
    expect(await screen.findByText('Remove…')).toBeInTheDocument()
  })

  it.each([
    ['setup.pdf', 422, 'record_file.type', 'setup.pdf is a program: programs cannot be attached. Allowed: PDF, pictures, text.'],
    ['scan.pdf', 413, 'record_file.too_large', 'scan.pdf is over 20 MB; a file may be at most 20 MB.'],
    ['more.pdf', 422, 'record_file.record_full', 'This record already holds 196 MB in 12 files; at most 200 MB. Remove a file first.'],
    ['photo.pdf', 422, 'record_file.mismatch', 'photo.pdf is a PNG picture, not a PDF: rename it .png.'],
  ])('a file the server refuses (%s, %s %s) shows its words beside the name, and nothing is added', async (name, status, code, words) => {
    const client = memory([])
    vi.mocked(client.upload).mockRejectedValueOnce(new ApiError(words, status, undefined, { error: { code, message: words, details: {} } }))
    show(client)
    const input = await screen.findByLabelText('File to attach')
    fireEvent.change(input, { target: { files: [new File(['%PDF-1.4'], name)] } })
    expect(await screen.findByText(`${name}: ${words}`)).toBeInTheDocument()
    expect(client.upload).toHaveBeenCalledTimes(1)
    expect(screen.getByText('No files')).toBeInTheDocument()
    expect(screen.getByText('Attach a file')).toBeInTheDocument()  // ready for the next one
  })

  it('refuses a file too large before sending, uploads a good one, and removes with a reason', async () => {
    const client = memory([row(1, 'a.pdf', 'application/pdf')])
    show(client)
    const input = await screen.findByLabelText('File to attach')
    fireEvent.change(input, { target: { files: [new File(['x'.repeat(2000)], 'big.pdf')] } })
    expect(await screen.findByText('big.pdf is 2 KB; a file may be at most 1000 bytes.')).toBeInTheDocument()
    expect(client.upload).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Note for the next file'), { target: { value: 'signed' } })
    fireEvent.change(input, { target: { files: [new File(['hello'], 'ok.txt')] } })
    await waitFor(() => expect(client.upload).toHaveBeenCalledTimes(1))
    expect(vi.mocked(client.upload).mock.calls[0][2]).toBe('signed')
    expect(await screen.findByText('ok.txt')).toBeInTheDocument()
    fireEvent.click(screen.getAllByText('Remove…')[1])
    fireEvent.change(await screen.findByLabelText(/Why is it removed/), { target: { value: 'wrong record' } })
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(client.remove).toHaveBeenCalledWith(7, 1, 'wrong record'))
  })
})

describe('RecordFilesTab, UX pass 12-24 (items 1-4)', () => {
  afterEach(() => vi.restoreAllMocks())
  const boxWidth = (px: number) => vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(
    { width: px, height: 600, top: 0, left: 0, right: px, bottom: 600, x: 0, y: 0, toJSON: () => ({}) } as DOMRect)

  it('1: says the size in one line and lists the types only when asked', async () => {
    show(memory([]))
    expect(await screen.findByText(/^One file at a time, at most 1000 bytes\.$/)).toBeInTheDocument()
    const list = screen.getByText('PDF, text, PNG picture.')
    expect(list).not.toBeVisible()                                   // deny: not shown at first
    const ask = screen.getByRole('button', { name: 'Which file types?' })
    expect(ask).toHaveAttribute('aria-expanded', 'false')
    expect(ask.getAttribute('aria-controls')).toBe(list.id)
    fireEvent.click(ask)
    expect(list).toBeVisible()                                       // admit: shown when asked
    expect(screen.getByRole('button', { name: 'Hide the file types' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('2: Replace and Remove are the same quiet button', async () => {
    show(memory([row(1, 'a.pdf', 'application/pdf')]))
    const remove = await screen.findByRole('button', { name: 'Remove…' })
    const replace = screen.getByText('Replace…').closest('button')!
    expect(replace.className).toBe(remove.className)
    expect(screen.getByText('Attach a file').closest('button')!.className).not.toBe(remove.className)  // Attach stays the bordered one
  })

  it('3: the name opens a viewable file; on a phone View and Download say so in words', async () => {
    boxWidth(390)
    const client = memory([row(1, 'notes.txt', 'text/plain'), row(2, 'report.docx', 'application/msword')], { 1: 'hello' })
    show(client)
    const list = await screen.findByRole('list', { name: 'Files' })
    fireEvent.click(within(list).getByRole('button', { name: 'notes.txt' }))
    expect(await screen.findByLabelText('notes.txt contents')).toHaveTextContent('hello')
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    expect(within(list).queryByRole('button', { name: 'report.docx' })).toBeNull()   // deny: not drawn, so not a link
    expect(within(list).getByRole('button', { name: 'View notes.txt' })).toHaveTextContent('View')
    expect(within(list).getByRole('button', { name: 'Download report.docx' })).toHaveTextContent('Download')
  })

  it('3: wide, the buttons stay icons; names only, the name is not a link', async () => {
    boxWidth(900)
    const wide = show(memory([row(1, 'notes.txt', 'text/plain')]))
    expect(await screen.findByRole('button', { name: 'View notes.txt' })).toHaveTextContent('')
    expect(screen.getByRole('button', { name: 'notes.txt' })).toBeInTheDocument()
    wide.unmount()
    show(memory([row(1, 'notes.txt', 'text/plain')]), { ...CAP, download: false })
    expect(await screen.findByText('notes.txt')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'notes.txt' })).toBeNull()
  })

  it('4: the note says it is for the next file', async () => {
    show(memory([]))
    expect(await screen.findByText('Note for the next file (optional)')).toBeInTheDocument()
  })
})
