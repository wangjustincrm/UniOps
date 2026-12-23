// A person's files on a record (uniops_base/record_files, docs/design/record-files.md §5): `{resource}/{id}/files`.
// The bytes come through the download route only (an attachment, never inline); the viewer draws them from a blob,
// choosing how by the type the server found from the bytes (`media_type`), never by the name.
import type { FileData, FileKind } from '../lib/files'
import type { HttpClient } from './ResourceClient'

/** One file on a record. Never its bytes. */
export interface RecordFileRow {
  id: number
  name: string
  note: string | null
  size: number
  /** The type found from the bytes when it was attached (application/pdf, image/png, text/csv, …). */
  media_type: string
  created_at: string
  created_by_name: string
}

/** /meta capabilities.attachments: the caps, the types, whether this person may attach and open. */
export interface RecordFilesCapability {
  /** May attach, replace and remove (the list's key; the record's own answer is /allowed `files`). */
  allowed: boolean
  /** May open the bytes (false: the names only, e.g. a masked field level or a stricter key). */
  download: boolean
  max_bytes: number
  max_record_bytes: number
  max_count: number
  types: { label: string; extensions: string[] }[]
}

export interface RecordFilesClient {
  basePath: string
  list: (id: number) => Promise<RecordFileRow[]>
  upload: (id: number, file: File, note?: string) => Promise<RecordFileRow>
  /** The bytes, typed with the stored media type (the server answers octet-stream). */
  content: (id: number, f: Pick<RecordFileRow, 'id' | 'name' | 'media_type'>) => Promise<FileData>
  replace: (id: number, fileId: number, file: File, reason: string, note?: string) => Promise<RecordFileRow>
  remove: (id: number, fileId: number, reason: string) => Promise<{ id: number; removed: boolean }>
}

type FileHttp = HttpClient & { file?: (path: string, fallbackName?: string) => Promise<FileData> }

export function createRecordFilesClient(http: FileHttp, basePath: string): RecordFilesClient {
  const base = basePath.replace(/\/$/, '')
  const form = (file: File, fields: Record<string, string | undefined>) => {
    const f = new FormData()
    f.append('file', file)
    for (const [k, v] of Object.entries(fields)) if (v !== undefined && v !== '') f.append(k, v)
    return f
  }
  const upload = <T,>(path: string, body: FormData) => {
    if (!http.upload) throw new Error('this API client cannot upload files')
    return http.upload<T>(path, body)
  }
  return {
    basePath: base,
    list: (id) => http.get<RecordFileRow[]>(`${base}/${id}/files`),
    upload: (id, file, note) => upload<RecordFileRow>(`${base}/${id}/files`, form(file, { note })),
    content: async (id, f) => {
      if (!http.file) throw new Error('this API client cannot read files')
      const got = await http.file(`${base}/${id}/files/${f.id}/content`, f.name)
      return { blob: got.blob, name: got.name || f.name, type: f.media_type }
    },
    replace: (id, fileId, file, reason, note) =>
      upload<RecordFileRow>(`${base}/${id}/files/${fileId}/replace`, form(file, { reason, note })),
    remove: (id, fileId, reason) => http.post<{ id: number; removed: boolean }>(`${base}/${id}/files/${fileId}/remove`, { reason }),
  }
}

const DRAWN_IMAGES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp'])
const TEXT_TYPES = new Set(['text/plain', 'text/csv', 'application/json', 'application/xml', 'message/rfc822'])

/** How the viewer shows a record file, from its stored type only (§12.3): a PDF and the pictures a browser draws from
 *  a blob, text as text (never HTML), anything else only downloaded. */
export function recordFileKind(mediaType: string): FileKind {
  const t = mediaType.toLowerCase()
  if (t === 'application/pdf') return 'pdf'
  if (DRAWN_IMAGES.has(t)) return 'image'
  if (TEXT_TYPES.has(t)) return 'text'
  return 'other'
}

/** "12 KB", "3.4 MB": as the server words its caps. */
export function sizeWords(n: number): string {
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} MB`
  if (n >= 1024) return `${Math.round(n / 1024)} KB`
  return `${n} bytes`
}

/** What the page can say before sending (only to answer quickly: the server decides): too large, or a name whose
 *  extension the record does not take. Null: send it. */
export function precheck(file: Pick<File, 'name' | 'size'>, cap: Pick<RecordFilesCapability, 'max_bytes' | 'types'>): string | null {
  if (file.size === 0) return `${file.name} is empty.`
  if (file.size > cap.max_bytes) return `${file.name} is ${sizeWords(file.size)}; a file may be at most ${sizeWords(cap.max_bytes)}.`
  const ext = /\.([^.]+)$/.exec(file.name)?.[1]?.toLowerCase()
  const known = cap.types.flatMap((t) => t.extensions)
  if (ext && !known.includes(ext)) return `${file.name}: a .${ext} file cannot be attached. Allowed: ${cap.types.map((t) => t.label).join(', ')}.`
  return null
}
