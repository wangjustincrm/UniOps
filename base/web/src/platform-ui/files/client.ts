// The base's file register, runs and run log (uniops_base/file_register, docs/design/file-register.md §5) over a
// module's HttpClient.
import type { Page, QuerySpec } from '../resource/querySpec'
import { createResourceClient, type HttpClient, type ResourceClient } from '../resource/ResourceClient'
import type { RunStatus } from '../connections/client'

export type FileDirection = 'IN' | 'OUT'
export type FileOrigin = 'CONNECTION' | 'APP' | 'PERSON'
export type FileStatus = 'PENDING' | 'PROCESSING' | 'PROCESSED' | 'FAILED' | 'SKIPPED' | 'DUPLICATE'
  | 'READY' | 'SENDING' | 'SENT' | 'SUPPRESSED' | 'REPLACED' | 'CANCELLED'

/** A record a file belongs to, named for the person reading: its title, or "#key" when they may not open it. */
export interface FileLinkRef { type: string; type_label: string; key: string; title: string; open: boolean }

/** One file received or sent. Never its bytes: those are the original's download (files.content.read). */
export interface FileRecord {
  id: number
  direction: FileDirection
  origin: FileOrigin
  connection_id: number | null
  /** The module's kind ("Contact notes"), or "UNKNOWN". */
  kind: string
  remote_name: string | null
  size: number | null
  remote_mtime: string | null
  sha256: string | null
  /** Its bytes are kept (a duplicate, a file too large or not ours keeps none). */
  has_content: boolean
  status: FileStatus
  /** Words only: why it failed, was skipped or ignored. */
  error: string | null
  replaced_by_id: number | null
  sent_at: string | null
  created_at: string
  /** The first 50 records it belongs to; `links_total` counts them all. */
  links: FileLinkRef[]
  links_total: number
  /** Why it belongs to no record ("Not read yet", "A duplicate of …"). */
  no_link_reason: string | null
  /** Always 0: a file has no version (its status refuses a repeat), the actions' rows need one. */
  version: number
}

/** One run of a scheduled job (a connection's pass, …). */
export interface JobRun {
  id: number
  job: string
  /** What it ran for (a connection's id), or null. */
  scope: string | null
  /** The scope in words (a connection's name), only for a reader who may open it; else absent or null. */
  scope_label?: string | null
  trigger: 'SCHEDULE' | 'MANUAL'
  status: RunStatus
  started_at: string
  heartbeat_at: string
  finished_at: string | null
  /** Its counts; `text` says them in words. */
  summary: Record<string, unknown> | null
  error: string | null
}

export type RunLogLevel = 'DEBUG' | 'INFO' | 'WARNING' | 'ERROR'

/** One line a run wrote: words only, never a server's reply or a secret. Append-only. */
export interface RunLogLine {
  id: number
  at: string
  run_id: number | null
  level: RunLogLevel
  step: string
  message: string
  connection_id: number | null
  file_id: number | null
  record_type: string | null
  record_key: string | null
  /** The file's name, only for a reader who may open it (else absent: the page says "#4"). */
  file_title?: string | null
  /** The run's job and start, in words on the page. */
  run_job?: string | null
  run_started_at?: string | null
}

export interface FilesClient {
  files: ResourceClient<FileRecord, never, never>
  runs: ResourceClient<JobRun, never, never>
  log: ResourceClient<RunLogLine, never, never>
  /** Saves the original as a download (files.content.read; each download is in the audit log). */
  downloadOriginal: (f: Pick<FileRecord, 'id' | 'remote_name'>) => Promise<void>
}

const versioned = (r: Omit<FileRecord, 'version'>): FileRecord => ({ ...r, version: 0 })

export function createFilesClient(http: HttpClient, paths: { files?: string; runs?: string; log?: string } = {}): FilesClient {
  const base = (paths.files ?? '/files').replace(/\/$/, '')
  const raw = createResourceClient<FileRecord, never, never>(http, base)
  return {
    files: {
      ...raw,
      list: async (spec: QuerySpec): Promise<Page<FileRecord>> => { const p = await raw.list(spec); return { ...p, items: p.items.map(versioned) } },
      get: async (id: number) => versioned(await raw.get(id)),
    },
    runs: createResourceClient<JobRun, never, never>(http, paths.runs ?? '/runs'),
    log: createResourceClient<RunLogLine, never, never>(http, paths.log ?? '/run-log'),
    downloadOriginal: (f) => {
      if (!http.download) throw new Error('this API client cannot download files')
      return http.download(`${base}/${f.id}/original`, f.remote_name || `file-${f.id}`)
    },
  }
}

export const FILES_READ = 'files.read'
export const FILES_CONTENT_READ = 'files.content.read'
export const FILES_RETRY = 'files.retry'
export const RUNS_READ = 'runs.read'
/** A run as the app's record pages name it (RecordNav: the app maps it to its Runs page's record route). Web only:
 *  JobRun is no server record type (RunRecordMixin, no record_type), so no /meta `refs` answers for it; a run is
 *  linked for whom holds runs.read, and the Runs page checks the read itself. */
export const RUN_RECORD_TYPE = 'runs.run'
