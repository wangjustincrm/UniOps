import type { RecordFileRow, RecordFilesCapability, RecordFilesClient } from '@uniops/base-ui'

// A record's files in memory (RecordFilesTab), as uniops_base/record_files gives them. Made up: no server is contacted;
// the type comes from the extension here only because there are no real bytes (the server finds it from the bytes).

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const TYPES: Record<string, string> = { pdf: 'application/pdf', png: 'image/png', txt: 'text/plain', csv: 'text/csv' }
const typeOf = (name: string) => TYPES[/\.([^.]+)$/.exec(name)?.[1]?.toLowerCase() ?? ''] ?? 'application/octet-stream'
let next = 3
const rows: RecordFileRow[] = [
  { id: 2, name: 'call-notes.txt', note: 'From the first call', size: 58, media_type: 'text/plain', created_at: '2026-12-22T16:10:00Z',
    created_by_name: 'Cam Contacts' },
  { id: 1, name: 'signed-terms.pdf', note: null, size: 9, media_type: 'application/pdf', created_at: '2026-12-22T15:40:00Z',
    created_by_name: 'Cam Contacts' },
]
const bytes = new Map<number, BlobPart>([[2, 'Call on Monday. <b>Not bold</b>: text is shown as text.'], [1, '%PDF-1.4']])

export const galleryRecordFilesCapability: RecordFilesCapability = { allowed: true, download: true, max_bytes: 20 * 1024 * 1024,
  max_record_bytes: 200 * 1024 * 1024, max_count: 100,
  types: [{ label: 'PDF', extensions: ['pdf'] }, { label: 'PNG picture', extensions: ['png'] }, { label: 'text', extensions: ['txt'] },
    { label: 'CSV', extensions: ['csv'] }] }

const add = (file: File, note?: string): RecordFileRow => {
  const r: RecordFileRow = { id: next++, name: file.name, note: note ?? null, size: file.size, media_type: typeOf(file.name),
    created_at: '2026-12-23T12:00:00Z', created_by_name: 'You' }
  rows.unshift(r)
  bytes.set(r.id, file)
  return r
}

export const galleryRecordFiles: RecordFilesClient = {
  basePath: '/gallery/contacts',
  list: async () => { await pause(); return [...rows] },
  upload: async (_id, file, note) => { await pause(); return add(file, note) },
  content: async (_id, f) => { await pause(); return { blob: new Blob([bytes.get(f.id) ?? '']), name: f.name, type: f.media_type } },
  replace: async (_id, fileId, file) => {
    await pause()
    const i = rows.findIndex((r) => r.id === fileId)
    if (i >= 0) rows.splice(i, 1)
    return add(file)
  },
  remove: async (_id, fileId) => {
    await pause()
    const i = rows.findIndex((r) => r.id === fileId)
    if (i >= 0) rows.splice(i, 1)
    return { id: fileId, removed: true }
  },
}
