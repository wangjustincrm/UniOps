import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import {
  AskHost, FILE_ACTIONS, FileLinks, FilesPage, HealthPage, PermissionProvider, RecordNavContext, RunLogPage, RunsPage, ViewsProvider,
  createFilesClient, type FileRecord, type HealthClient, type HealthRead, type JobRun, type RecordNav,
} from './index'
import type { ListMeta } from './resource/listMeta'
import type { HttpClient } from './resource/ResourceClient'
import type { ViewsClient } from './resource/viewsApi'
import { openTab } from './testing'
import { linksRepeatWhy } from './files/FilesPage'

// The file register's pages (docs/design/file-register.md §5): a file's records named only for whom may open them,
// the original only with files.content.read (a download, never shown), Read again / Ignore only on a stuck received
// file, the runs in words, and Health's last runs.

const FILE: Omit<FileRecord, 'version'> = {
  id: 5, direction: 'IN', origin: 'CONNECTION', connection_id: 1, kind: 'Contact notes', remote_name: 'notes-1.csv', size: 120,
  remote_mtime: '2026-12-23T10:00:00Z', sha256: 'ab'.repeat(32), has_content: true, status: 'PROCESSED', error: null,
  replaced_by_id: null, sent_at: null, created_at: '2026-12-23T10:05:00Z', links_total: 2, no_link_reason: null,
  links: [{ type: 'contacts.contact', type_label: 'Contact', key: '1', title: 'Ann Lee', open: true },
    { type: 'contacts.contact', type_label: 'Contact', key: '2', title: '#2', open: false }],
}
const STUCK: Omit<FileRecord, 'version'> = { ...FILE, id: 6, remote_name: 'bad.csv', status: 'FAILED', kind: 'UNKNOWN', error: 'row 2 has no number', links: [], links_total: 0, no_link_reason: 'Not read: row 2 has no number' }
const meta: ListMeta = { version: 1, searchable: true, default_sort: ['-created_at'], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }
const views: ViewsClient = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }
const nav: RecordNav = { href: (r) => `/contacts/${r.key}`, open: vi.fn(), isOpen: () => false, subscribe: () => () => {}, readable: () => true }

function fakeHttp(rows: unknown[], audit: unknown[] = [], listMeta: ListMeta = meta) {
  const get = vi.fn(async (url: string) => (url.includes('/meta') ? listMeta : url.includes('/audit') ? audit : { items: rows, total: rows.length }))
  const download = vi.fn(async () => {})
  const post = vi.fn(async () => ({ action: 'x', dry_run: false, results: [], counts: { done: 1, skipped: 0, failed: 0 } }))
  return { http: { get, post, put: post, download } as unknown as HttpClient, get, download, post }
}

function show(node: React.ReactNode, granted: string[]) {
  return render(<MemoryRouter><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AskHost />
    <RecordNavContext.Provider value={nav}><PermissionProvider can={(k) => granted.includes(k)}><ViewsProvider client={views}>{node}</ViewsProvider></PermissionProvider></RecordNavContext.Provider>
  </QueryClientProvider></MemoryRouter>)
}

describe('file register', () => {
  it('the client gives each file a version for the actions, and downloads the original from its own path', async () => {
    const { http, download } = fakeHttp([FILE])
    const c = createFilesClient(http)
    expect((await c.files.list({ page: 1, pageSize: 50 })).items[0].version).toBe(0)
    await c.downloadOriginal({ id: 5, remote_name: 'notes-1.csv' })
    expect(download).toHaveBeenCalledWith('/files/5/original', 'notes-1.csv')
  })

  it('names a linked record as a link only where it may be opened, else its name only; none: why', () => {
    show(<><FileLinks file={FILE} /><FileLinks file={STUCK} /></>, [])
    expect(screen.getByRole('link', { name: 'Ann Lee' })).toHaveAttribute('href', '/contacts/1')  // admit
    expect(screen.queryByRole('link', { name: '#2' })).toBeNull()                                // deny: named only
    // UX 13: said in the text (touch and keyboard never see the title), with the record's type
    expect(screen.getByTitle('Contact: you may not open it')).toHaveTextContent(/^Contact #2 \(no access\)$/)
    expect(screen.getByText('Not read: row 2 has no number')).toBeTruthy()
  })

  it('Read again and Ignore fit only a stuck received file, Read again only with its bytes', () => {
    const [again, ignore] = FILE_ACTIONS
    const v = (r: Omit<FileRecord, 'version'>) => ({ ...r, version: 0 })
    expect(again.eligible!(v(FILE))).toMatch(/Only a received file nobody could read \(it is Read\)/)
    expect(ignore.eligible!(v(FILE))).not.toBe(true)
    expect(again.eligible!(v(STUCK))).toBe(true)
    expect(ignore.eligible!(v(STUCK))).toBe(true)
    expect(again.eligible!(v({ ...STUCK, has_content: false }))).toMatch(/never downloaded/)
    expect(ignore.eligible!(v({ ...STUCK, has_content: false }))).toBe(true)
    expect(ignore.input).toEqual({ reason: { label: 'Why it can be ignored' } })
  })

  it('a reader opens a file and sees no download; who holds files.content.read downloads it', async () => {
    const { http, download } = fakeHttp([FILE])
    const { unmount } = show(<FilesPage client={createFilesClient(http)} />, ['files.read'])
    fireEvent.click(await screen.findByText('notes-1.csv'))
    const sheet = await screen.findByRole('dialog', { name: 'notes-1.csv' })
    expect(within(sheet).queryByRole('button', { name: /Download the original/ })).toBeNull()  // deny
    expect(within(sheet).queryByRole('tab', { name: /^Log/ })).toBeNull()  // no runs.read: no Log tab
    unmount()
    show(<FilesPage client={createFilesClient(http)} runsReadable />, ['files.read', 'files.content.read', 'runs.read'])
    fireEvent.click(await screen.findByText('notes-1.csv'))
    const again = await screen.findByRole('dialog', { name: 'notes-1.csv' })
    expect(within(again).getByRole('tab', { name: /^Log/ })).toBeTruthy()
    fireEvent.click(within(again).getByRole('button', { name: /Download the original/ }))  // admit
    await waitFor(() => expect(download).toHaveBeenCalledWith('/files/5/original', 'notes-1.csv'))
  })

  it("a file's History says its status as the page does (Waiting → Read), not PENDING → PROCESSED", async () => {
    const audit = [{ id: 1, at: '2026-12-23T10:06:00Z', user_name: 'System', action: 'update', before: { status: 'PENDING' }, after: { status: 'PROCESSED' }, reason: null }]
    const { http } = fakeHttp([FILE], audit)
    show(<FilesPage client={createFilesClient(http)} />, ['files.read'])
    fireEvent.click(await screen.findByText('notes-1.csv'))
    const sheet = await screen.findByRole('dialog', { name: 'notes-1.csv' })
    await openTab(sheet, 'History')
    const line = await within(sheet).findByText('status')
    expect(line.parentElement!.textContent).toBe('status: Waiting → Read')
    expect(within(sheet).queryByText(/PROCESSED/)).toBeNull()
  })

  it("a log line's run and file are links where this reader may open them, their numbers otherwise", async () => {
    const line = { id: 1, at: '2026-12-23T10:05:00Z', run_id: 49, level: 'INFO', step: 'read', message: 'read notes-1.csv',
      connection_id: 1, file_id: 5, record_type: null, record_key: null }
    const fileField = { name: 'file_id', label: 'File', type: 'number', enum_values: [], filterable: true, sortable: true, groupable: false,
      operators: ['eq'], ref: { type: 'files.file', key: 'file_id' } } as ListMeta['fields'][number]
    const logMeta = (readable: boolean): ListMeta => ({ ...meta, fields: [fileField], refs: { 'files.file': { readable } } })
    // admit: runs.read and a readable file type
    const { http } = fakeHttp([line], [], logMeta(true))
    const { unmount } = show(<RunLogPage client={createFilesClient(http)} />, ['runs.read', 'files.read'])
    expect(await screen.findByRole('link', { name: '#49' })).toHaveAttribute('href', '/contacts/49')  // the test nav's address
    expect(screen.getByRole('link', { name: '#5' })).toHaveAttribute('href', '/contacts/5')
    unmount()
    // deny: no runs.read (a file's Log tab shown to someone without it), and /meta says the file type is not readable
    const other = fakeHttp([line], [], logMeta(false))
    show(<RunLogPage client={createFilesClient(other.http)} />, [])
    expect(await screen.findByText('#49')).toBeInTheDocument()
    expect(screen.getByText('#5')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '#49' })).toBeNull()
    expect(screen.queryByRole('link', { name: '#5' })).toBeNull()
  })

  it('UX 9: a log line says its file by name and its run by job and start where the server gives them', async () => {
    const line = { id: 1, at: '2026-12-23T10:05:00Z', run_id: 49, level: 'INFO', step: 'read', message: 'read notes-1.csv',
      connection_id: 1, file_id: 5, record_type: null, record_key: null, file_title: 'notes-1.csv', run_job: 'connection', run_started_at: '2026-12-23T10:00:00Z' }
    const fileField = { name: 'file_id', label: 'File', type: 'number', enum_values: [], filterable: true, sortable: true, groupable: false,
      operators: ['eq'], ref: { type: 'files.file', key: 'file_id' } } as ListMeta['fields'][number]
    const { http } = fakeHttp([line, { ...line, id: 2, file_title: null, run_job: null }], [], { ...meta, fields: [fileField], refs: { 'files.file': { readable: true } } })
    show(<RunLogPage client={createFilesClient(http)} />, ['runs.read', 'files.read'])
    expect(await screen.findByRole('link', { name: 'notes-1.csv' })).toHaveAttribute('href', '/contacts/5')
    expect(screen.getByRole('link', { name: /^connection · Dec 23, 2026/ })).toHaveAttribute('href', '/contacts/49')
    expect(screen.getByRole('link', { name: '#5' })).toBeInTheDocument()     // no name given: the number, as before
    expect(screen.getByRole('link', { name: '#49' })).toBeInTheDocument()
  })

  it('lists the runs with what happened in words', async () => {
    const run: JobRun = { id: 9, job: 'connection', scope: '1', trigger: 'MANUAL', status: 'PARTIAL', started_at: '2026-12-23T10:00:00Z',
      heartbeat_at: '2026-12-23T10:00:05Z', finished_at: '2026-12-23T10:00:06Z', summary: { text: '4 listed: 2 stored, 1 duplicate, 1 not ours' }, error: null }
    const { http } = fakeHttp([run])
    show(<RunsPage client={createFilesClient(http)} />, ['runs.read'])
    expect(await screen.findByText('4 listed: 2 stored, 1 duplicate, 1 not ours')).toBeTruthy()
    expect(screen.getByText('Partly failed')).toBeTruthy()
    expect(screen.getByText('Run now')).toBeTruthy()
  })

  it("a run says its connection by name where the server gives one, else its scope as stored", async () => {
    const run: JobRun = { id: 9, job: 'connection', scope: 'connection:1', scope_label: 'Partner SFTP', trigger: 'MANUAL', status: 'SUCCEEDED',
      started_at: '2026-12-23T10:00:00Z', heartbeat_at: '2026-12-23T10:00:05Z', finished_at: '2026-12-23T10:00:06Z', summary: null, error: 'one' }
    const { http } = fakeHttp([run, { ...run, id: 8, scope: 'connection:2', scope_label: null, error: 'two' }])
    show(<RunsPage client={createFilesClient(http)} />, ['runs.read'])
    expect(await screen.findByText('connection · Partner SFTP')).toBeTruthy()
    expect(screen.queryByText('connection · connection:1')).toBeNull()   // deny: not the raw scope where a name is known
    expect(screen.getByText('connection · connection:2')).toBeTruthy()   // no name: as stored
  })

  it('Health lists the last runs, a failure in words', async () => {
    const read: HealthRead = { result: 'PASSED', checked_at: '2026-12-23T10:00:00Z', app: 'demo', checks: [], features: [], switches: [],
      secrets_set: [], tasks: [], log_levels: [], last_runs: [{ id: 3, job: 'connection', scope: '1', trigger: 'SCHEDULE', status: 'FAILED',
        started_at: '2026-12-23T09:00:00Z', finished_at: '2026-12-23T09:00:01Z', error: 'The server refused the login' }] }
    render(<QueryClientProvider client={new QueryClient()}><HealthPage client={{ read: async () => read } as HealthClient} /></QueryClientProvider>)
    const table = await screen.findByRole('table', { name: 'Last runs' })
    const row = within(table).getByText('The server refused the login').closest('tr') as HTMLElement
    expect(within(row).getByText('Failed')).toBeTruthy()
    expect(within(row).getByText('Scheduled')).toBeTruthy()
  })

  it('UX 16: a run\'s job says the connection by name where the server names it, else its scope as stored', async () => {
    const run = { trigger: 'SCHEDULE' as const, status: 'SUCCEEDED' as const, started_at: '2026-12-23T09:00:00Z', finished_at: null, error: null }
    const read: HealthRead = { result: 'PASSED', checked_at: '2026-12-23T10:00:00Z', app: 'demo', checks: [], features: [], switches: [],
      secrets_set: [], tasks: [], log_levels: [], last_runs: [{ ...run, id: 4, job: 'connection', scope: 'connection:1', scope_label: 'Partner SFTP' },
        { ...run, id: 3, job: 'connection', scope: 'connection:9', scope_label: null }, { ...run, id: 2, job: 'cleanup', scope: null }] }
    render(<QueryClientProvider client={new QueryClient()}><HealthPage client={{ read: async () => read } as HealthClient} /></QueryClientProvider>)
    const table = await screen.findByRole('table', { name: 'Last runs' })
    expect(within(table).getByText('connection · Partner SFTP')).toBeTruthy()
    expect(within(table).queryByText('connection · connection:1')).toBeNull()   // deny: not the raw key where a name is known
    expect(within(table).getByText('connection · connection:9')).toBeTruthy()   // no name: as stored
    expect(within(table).getByText('cleanup')).toBeTruthy()
  })
})

describe('Files list, UX pass 12-24 (items 11-13)', () => {
  const DUP: Omit<FileRecord, 'version'> = { ...FILE, id: 7, remote_name: 'notes-1-again.csv', status: 'DUPLICATE', has_content: false,
    error: 'the same bytes as file 5', links: [], links_total: 0, no_link_reason: 'the same bytes as file 5' }

  it('12: Belongs to repeats nothing Why says; a file with links, or a reason Why does not hold, still shows', () => {
    expect(linksRepeatWhy(DUP)).toBe(true)
    expect(linksRepeatWhy(STUCK)).toBe(true)                                   // "Not read: <the error>"
    expect(linksRepeatWhy(FILE)).toBe(false)                                   // deny: it has links
    expect(linksRepeatWhy({ ...DUP, error: null, no_link_reason: 'A duplicate of a file already received' })).toBe(false)  // Why is empty
  })

  it('11 + 12: the direction is a column of its own, and a duplicate says "—" under Belongs to', async () => {
    const { http } = fakeHttp([FILE, DUP])
    show(<FilesPage client={createFilesClient(http)} />, ['files.read'])
    await screen.findByText('notes-1-again.csv')
    expect(screen.getByRole('columnheader', { name: /Direction/ })).toBeInTheDocument()
    const name = screen.getByText('notes-1.csv').closest('td')!
    expect(name.textContent).toBe('notes-1.csv')                                // no "Received" before the name
    const dup = screen.getByText('notes-1-again.csv').closest('tr')!
    const cells = [...dup.querySelectorAll('td')].map((c) => c.textContent)
    expect(cells).toContain('—')
    expect(cells.filter((c) => c?.includes('the same bytes as file 5'))).toHaveLength(1)   // once: under Why only
    expect(within(dup).getByText('Received')).toBeInTheDocument()               // the direction is still said, in its column
  })
})
