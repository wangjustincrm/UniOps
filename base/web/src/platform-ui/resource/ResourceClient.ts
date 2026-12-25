import { toSearchParams, type Page, type QuerySpec } from './querySpec'
import type { FieldLevel, ListMeta } from './listMeta'
import type { FileData } from '../lib/files'
import { createRecordFilesClient, type RecordFilesClient } from './recordFiles'

/** What the business API client provides. Paths are relative to its base. */
export interface HttpClient {
  get: <T>(path: string) => Promise<T>
  post: <T>(path: string, body?: unknown) => Promise<T>
  put: <T>(path: string, body: unknown) => Promise<T>
  /** A partial change (a delta such as `{add, remove}`) — needed by the identity screens only. */
  patch?: <T>(path: string, body: unknown) => Promise<T>
  /** multipart upload — needed for CSV import only */
  upload?: <T>(path: string, form: FormData) => Promise<T>
  /** Saves an authenticated GET as a file — needed for exports only. The name is the server's, else `name`;
   *  `own`: always `name`. */
  download?: (path: string, name: string, own?: boolean) => Promise<void>
  /** An authenticated GET as the browser's file (its blob, name and type) — needed for record files' viewer only. */
  file?: (path: string, fallbackName?: string) => Promise<FileData>
  /** An authenticated POST answered with a file — needed for a record's "Print / PDF" only. */
  postFile?: (path: string, fallbackName?: string) => Promise<FileData>
}

export interface RowIssue {
  row: number
  column: string | null
  code: string
  message: string
}

export interface RowPlan {
  row: number
  key: string
  action: 'create' | 'update' | 'unchanged'
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
}

export interface ImportReport {
  ok: boolean
  dry_run: boolean
  written: boolean
  errors: RowIssue[]
  rows: RowPlan[]
  counts: Record<'create' | 'update' | 'unchanged', number>
}

export interface AuditEntry {
  id: number
  at: string
  user_name: string
  action: 'create' | 'update' | 'delete' | 'print'  // print: who printed which document (never a value)
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  reason: string | null
  /** How many changed fields are kept from this person (field access). */
  withheld?: number
}

/** One verb on one record: allowed, or the code and reason it is not (e.g. data_rule.write_denied). */
export interface Allowance { allowed: boolean; code: string | null; reason: string | null }
/** `write`: change it; `remove`: deactivate (only on a record that can be deactivated); `fields`: the fields below
 *  editable for this person (field access, P1.4), absent when there are none. */
export interface RecordAllowed { write: Allowance; remove?: Allowance; fields?: Record<string, FieldLevel>
  /** Where the record takes a person's files: whether this person may change them now, and why not. */
  files?: Allowance
  /** Where the type has a workflow: the transitions out of the record's state, each allowed or why not. */
  transitions?: OpenTransition[] }

/** A transition a person could take on this record now (`/allowed`, `/transitions`). */
export interface OpenTransition { id: string; label: string; to: string; reason: 'none' | 'optional' | 'required'; allowed: boolean
  why_not: string | null }

export interface ResourceClient<TRead, TCreate, TUpdate> {
  basePath: string
  list: (spec: QuerySpec) => Promise<Page<TRead>>
  /** How many rows the query selects, nothing else (`GET <resource>/count`): the search panel's "Search (42)". */
  count: (spec: QuerySpec) => Promise<{ total: number }>
  /** The list's fields, labels, types and operators (`GET <resource>/meta`). */
  meta: () => Promise<ListMeta>
  /** The values of a field already in the list, for the search panel. */
  suggest: (field: string, query: string) => Promise<string[]>
  get: (id: number) => Promise<TRead>
  create: (data: TCreate) => Promise<TRead>
  /** `data` holds only the fields to change; a field set to null is cleared. */
  update: (id: number, data: Partial<TUpdate>, version?: number) => Promise<TRead>
  deactivate: (id: number) => Promise<TRead>
  /** What the person may do to this record now (`GET <resource>/<id>/allowed`, where the resource is writable): the
   *  same engine as the operations (the write key, then the data rules of Edit and Delete), each with the reason. */
  allowed?: (id: number) => Promise<RecordAllowed>
  /** Every row the query selects, as a file the back end serves under the resource (default its
   *  CSV export; e.g. "report/settlements.pdf"): the list's filters and sort, no paging. */
  exportPath: (spec: QuerySpec, file?: string, columns?: string[]) => string
  /** Saves the CSV of every row the query selects (its name is the server's, unless the page gives one). */
  exportCsv: (spec: QuerySpec, columns?: string[], name?: string) => Promise<void>
  importCsv: (file: File, dryRun: boolean) => Promise<ImportReport>
  /** A record action on one record or many (`POST <resource>/actions/<id>`, platform/bulk_actions.py). */
  action: (actionId: string, body: ActionRunBody) => Promise<ActionOut>
  /** A record's audit history, newest first (`GET <resource>/<id>/audit`, where the list offers it). */
  history: (id: number) => Promise<AuditEntry[]>
  /** One sensitive path's real value (`POST <resource>/<id>/reveal?field=`, where /meta says it is revealable); the
   *  server checks the reveal permission and the record's read, and logs who looked, never the value. */
  reveal: (id: number, field: string) => Promise<{ field: string; value: unknown }>
  /** A person's files on a record (`<resource>/<id>/files`, where /meta capabilities.attachments says so). */
  files?: RecordFilesClient
  /** The record's PDF as this person may see it (`POST <resource>/<id>/print.pdf`, where /meta capabilities.print
   *  says so): a POST, as it is audited and leaves a "Printed" line in the record's History. */
  print?: (id: number) => Promise<FileData>
}

/** What a record action is run on: {id: version} as the person saw them, or "all matching" (the list's query
 *  string, with how many the person was told match). `dry_run`: what would happen, nothing written. */
export interface ActionRunBody {
  ids?: Record<string, number | null>
  query?: string
  expected?: number
  input?: unknown
  /** Why, where the action asks for it. */
  reason?: string
  dry_run?: boolean
  /** With `ids`: the page's scope (`field:op:value`); the server refuses an id outside it (with `query` it is in the query). */
  scope?: string[]
}
export interface ActionResultRow {
  id: number; status: 'done' | 'skipped' | 'failed'; reason?: string | null; version?: number | null
  /** Why it was not done, for the page's words (entity.stale …); what to say of a done one. */
  code?: string | null; note?: string | null
  /** Done, and yet not what was asked for (a file that failed its checks): said as an error. */
  problem?: string | null
  /** It takes the record out of what this person may see (a dry run says so before it runs). */
  leaves_sight?: boolean
}
export interface ActionOut { action: string; dry_run: boolean; results: ActionResultRow[]; counts: Record<'done' | 'skipped' | 'failed', number> }

/** A client for one resource served by the back end's `resource_router`. The
 *  types come from the business code (generated from the OpenAPI schema). */
export function createResourceClient<TRead, TCreate, TUpdate = TCreate>(
  http: HttpClient,
  basePath: string,
): ResourceClient<TRead, TCreate, TUpdate> {
  const base = basePath.replace(/\/$/, '')
  const exportPath = (spec: QuerySpec, file = 'export.csv', columns?: string[]): string => {
    const p = toSearchParams(spec)
    p.delete('page')
    p.delete('page_size')
    if (columns?.length) p.set('columns', columns.join(','))  // the columns the user sees, in their order
    const qs = p.toString()
    const path = `${base}/${file.replace(/^\/+/, '')}`
    return qs ? `${path}?${qs}` : path
  }
  return {
    basePath: base,
    list: (spec) => http.get<Page<TRead>>(`${base}?${toSearchParams(spec)}`),
    count: (spec) => { const p = toSearchParams(spec); p.delete('page'); p.delete('page_size'); return http.get<{ total: number }>(`${base}/count?${p}`) },
    meta: () => http.get<ListMeta>(`${base}/meta`),
    suggest: (field, query) => http.get<string[]>(`${base}/suggest?${new URLSearchParams({ field, q: query })}`),
    get: (id) => http.get<TRead>(`${base}/${id}`),
    create: (data) => http.post<TRead>(base, data),
    update: (id, data, version) =>
      http.put<TRead>(version === undefined ? `${base}/${id}` : `${base}/${id}?version=${version}`, data),
    deactivate: (id) => http.post<TRead>(`${base}/${id}/deactivate`),
    allowed: (id) => http.get<RecordAllowed>(`${base}/${id}/allowed`),
    exportPath,
    exportCsv: (spec, columns, name) => {
      if (!http.download) throw new Error('this API client cannot download files')
      const fallback = `${base.replace(/^\/+/, '').replace(/\//g, '-')}.csv`
      return http.download(exportPath(spec, undefined, columns), name ?? fallback, name !== undefined)
    },
    history: (id) => http.get<AuditEntry[]>(`${base}/${id}/audit`),
    reveal: (id, field) => http.post<{ field: string; value: unknown }>(`${base}/${id}/reveal?${new URLSearchParams({ field })}`),
    action: (actionId, body) => http.post<ActionOut>(`${base}/actions/${actionId}`, body),
    files: createRecordFilesClient(http, base),
    print: async (id) => {
      if (!http.postFile) throw new Error('this API client cannot print')
      const f = await http.postFile(`${base}/${id}/print.pdf`, `${id}.pdf`)
      return { ...f, type: 'application/pdf' }
    },
    importCsv: (file, dryRun) => {
      if (!http.upload) throw new Error('this API client cannot upload files')
      const form = new FormData()
      form.append('file', file)
      return http.upload<ImportReport>(`${base}/import.csv?dry_run=${dryRun}`, form)
    },
  }
}
