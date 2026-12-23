import type { ActionOut, FileRecord, FilesClient, JobRun, ListMeta, Page, QuerySpec, RunLogLine } from '@uniops/base-ui'

// The file register in memory (FilesPage, RunsPage, the run log), as uniops_base/file_register gives it. Made up: no
// server is contacted and no file's contents exist here (a download says so).

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const META = { version: 1, searchable: true, default_sort: ['-created_at'], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] } as unknown as ListMeta
const at = (m: number) => `2026-12-22T16:${String(m).padStart(2, '0')}:00Z`
const file = (id: number, e: Partial<FileRecord>): FileRecord => ({
  id, direction: 'IN', origin: 'CONNECTION', connection_id: 1, kind: 'Contact notes', remote_name: null, size: 120, remote_mtime: at(0),
  sha256: null, has_content: true, status: 'PROCESSED', error: null, replaced_by_id: null, sent_at: null, created_at: at(id), links: [],
  links_total: 0, no_link_reason: null, version: 0, ...e,
})
let files: FileRecord[] = [
  file(1, { remote_name: 'notes-1.csv', sha256: '9f2c'.repeat(16), links_total: 2, links: [
    { type: 'contacts.contact', type_label: 'Contact', key: '1', title: 'Ann Lee', open: true },
    { type: 'contacts.contact', type_label: 'Contact', key: '2', title: '#2', open: false }] }),
  file(2, { remote_name: 'notes-copy.csv', status: 'DUPLICATE', has_content: false, error: 'A duplicate of file 1 (the same bytes)', no_link_reason: 'A duplicate of file 1 (the same bytes)' }),
  file(3, { remote_name: 'readme.txt', kind: 'UNKNOWN', status: 'SKIPPED', has_content: false, error: 'Not ours', no_link_reason: 'Not ours' }),
  file(4, { remote_name: 'notes-bad.csv', kind: 'UNKNOWN', status: 'FAILED', sha256: '41ab'.repeat(16), error: 'row 3 has no contact number', no_link_reason: 'Not read: row 3 has no contact number' }),
]
const RUNS: JobRun[] = [
  { id: 2, job: 'connection', scope: '1', trigger: 'SCHEDULE', status: 'SUCCEEDED', started_at: at(10), heartbeat_at: at(10), finished_at: at(10),
    summary: { text: '4 listed: 4 already here' }, error: null },
  { id: 1, job: 'connection', scope: '1', trigger: 'MANUAL', status: 'PARTIAL', started_at: at(5), heartbeat_at: at(5), finished_at: at(5),
    summary: { text: '4 listed: 1 stored, 1 duplicate, 1 not ours, 1 failed' }, error: null },
]
const LOG: RunLogLine[] = [
  { id: 3, at: at(5), run_id: 1, level: 'INFO', step: 'intake', message: 'Partner: would have written: move notes-1.csv to /out/partner/archive (writing is not allowed here); the file stays', connection_id: 1, file_id: 1, record_type: null, record_key: null },
  { id: 2, at: at(5), run_id: 1, level: 'ERROR', step: 'intake', message: 'Partner: notes-bad.csv could not be read: row 3 has no contact number', connection_id: 1, file_id: 4, record_type: null, record_key: null },
  { id: 1, at: at(5), run_id: 1, level: 'INFO', step: 'intake', message: 'Partner: notes-1.csv stored, linked to 2 contacts', connection_id: 1, file_id: 1, record_type: null, record_key: null },
]

/** The rows a fixed filter (a run's or a file's own log) keeps: only `eq` on a field. */
const matching = <T,>(rows: T[], spec: QuerySpec): T[] =>
  rows.filter((r) => (spec.filters ?? []).every((f) => f.op !== 'eq' || String((r as Record<string, unknown>)[f.field]) === String(f.value)))
const list = <T,>(rows: () => T[], basePath: string) => ({
  basePath, meta: async () => META,
  list: async (spec: QuerySpec) => { await pause(); const items = matching(rows(), spec); return { items, total: items.length } as Page<T> },
  count: async (spec: QuerySpec) => ({ total: matching(rows(), spec).length }),
  history: async () => [],
})
const done = (id: string, ids: number[]): ActionOut => ({ action: id, dry_run: false, counts: { done: ids.length, skipped: 0, failed: 0 },
  results: ids.map((i) => ({ id: i, status: 'done' })) })

export const galleryFiles: FilesClient = {
  files: {
    ...list(() => files, '/gallery/files'),
    get: async (id: number) => ({ ...files.find((f) => f.id === id)! }),
    action: async (actionId: string, body: { ids?: Record<string, number | null>; dry_run?: boolean; reason?: string }) => {
      await pause()
      const ids = Object.keys(body.ids ?? {}).map(Number)
      if (!body.dry_run) {
        files = files.map((f) => (!ids.includes(f.id) ? f : actionId === 'ignore'
          ? { ...f, status: 'SKIPPED', error: `Ignored by you: ${body.reason ?? ''}`, no_link_reason: `Ignored by you: ${body.reason ?? ''}` }
          : { ...f, status: 'FAILED', error: 'It still cannot be read: row 3 has no contact number' }))
      }
      return done(actionId, ids)
    },
  } as unknown as FilesClient['files'],
  runs: list(() => RUNS, '/gallery/runs') as unknown as FilesClient['runs'],
  log: list(() => LOG, '/gallery/run-log') as unknown as FilesClient['log'],
  downloadOriginal: async () => { await pause(); throw new Error('The gallery keeps no file contents: on a real page this saves the original.') },
}

/** One file as it stands now (the FileLinks sample). */
export const galleryFile = (id: number): FileRecord => ({ ...files.find((f) => f.id === id)! })
