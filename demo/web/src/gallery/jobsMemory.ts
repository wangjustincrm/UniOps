// A small list that follows its own work, in memory: import jobs that move Queued → Running → Done a step at a time,
// one step each time the list is read, so the list's live refresh ("N in progress · refreshing") has something to
// follow. Its table settings (which rows are in progress, how often, when to stop) are kept here too, as the server's
// table_settings_router would keep them. Nothing goes over the network.
import type { ListMeta, Page, QuerySpec, TableSettingsCandidate, TableSettingsClient, TableSettingsDoc, TableSettingsRead } from '@uniops/base-ui'

export const JOB_STATUSES = ['Queued', 'Running', 'Done', 'Failed'] as const

export interface Job {
  id: number
  name: string
  status: string
  urgent: boolean
  steps_left: number
  version: number
  started_at: string
}

const pause = (ms = 80) => new Promise<void>((res) => setTimeout(res, ms))
const NAMES = ['Price list, Ontario', 'Customer import', 'Stock count, Calgary', 'Invoices, November', 'Price list, Quebec', 'Supplier import']

const jobs: Job[] = NAMES.map((name, i) => ({
  id: i + 1, name, urgent: i % 3 === 1, version: 1, started_at: new Date(Date.now() - (i + 1) * 3_600_000).toISOString(),
  ...(i < 2 ? { status: i === 0 ? 'Running' : 'Queued', steps_left: 4 + i * 2 } : { status: i === 4 ? 'Failed' : 'Done', steps_left: 0 }),
}))

/** One step of work per read: a queued job starts, a running one moves on, and ends when its steps are done. */
function work() {
  for (const j of jobs) {
    if (j.status === 'Queued') Object.assign(j, { status: 'Running', version: j.version + 1 })
    else if (j.status === 'Running' && --j.steps_left <= 0) Object.assign(j, { status: 'Done', version: j.version + 1 })
  }
}

/** Start the first `n` jobs again (the sample's button), so the live refresh shows again. */
export function startJobs(n = 3) {
  jobs.slice(0, n).forEach((j, i) => Object.assign(j, { status: 'Queued', steps_left: 3 + i * 2, version: j.version + 1, started_at: new Date().toISOString() }))
}

// ── table settings: the code's default and an administrator's saved override ──
export const JOBS_RESOURCE = 'gallery/jobs'
const DEFAULT: TableSettingsDoc = { schema: 1, live: { in_progress: [{ field: 'status', op: 'in', value: ['Queued', 'Running'] }], every_seconds: 5, stop_after_quiet_minutes: 3 } }
const CANDIDATES: TableSettingsCandidate[] = [
  { name: 'status', label: 'Status', type: 'enum', ops: ['eq', 'in', 'is_null', 'not_null'], enum_values: [...JOB_STATUSES] },
  { name: 'urgent', label: 'Urgent', type: 'bool', ops: ['eq'], enum_values: ['true', 'false'] },
  { name: 'name', label: 'Name', type: 'text', ops: ['eq', 'in', 'is_null', 'not_null'], enum_values: [] },
]
let saved: TableSettingsRead['saved'] = null

const read = (): TableSettingsRead => ({
  resource: JOBS_RESOURCE, effective: saved?.doc ?? DEFAULT, default: DEFAULT, saved, stale: false, stale_reason: null, candidates: CANDIDATES,
})
/** The platform's error shape, so the dialog's messages read it. */
const refused = (code: string, message: string) => Object.assign(new Error(message), { body: { error: { code, message, details: {} } } })
const fresh = (version?: number) => {
  if ((saved?.version ?? undefined) !== version) throw refused('entity.stale', 'someone else changed these settings')
}

export const jobsTableSettings: TableSettingsClient = {
  get: async () => { await pause(); return read() },
  save: async (_resource, doc, version) => {
    await pause()
    fresh(version)
    saved = { doc, version: (saved?.version ?? 0) + 1, updated_by_name: 'Gallery User', updated_at: new Date().toISOString() }
    return read()
  },
  reset: async (_resource, version) => { await pause(); fresh(version); saved = null; return read() },
}

// ── the list ─────────────────────────────────────────────────────────────────
const field = (name: string, label: string, type: 'text' | 'enum' | 'bool' | 'datetime', enum_values: string[] = []) => ({
  name, label, type, enum_values, filterable: true, sortable: true, groupable: false, in_row: true,
  operators: type === 'enum' ? ['in', 'not_in', 'eq', 'ne'] : type === 'bool' ? ['eq', 'ne'] : type === 'datetime' ? ['gte', 'lte', 'between'] : ['contains', 'eq'],
})
const meta = (): ListMeta => ({
  version: 1, searchable: true, default_sort: ['id'],
  fields: [field('name', 'Name', 'text'), field('status', 'Status', 'enum', [...JOB_STATUSES]), field('urgent', 'Urgent', 'bool'), field('started_at', 'Started', 'datetime')],
  views: [{ key: 'all', name: 'All jobs', state: { version: 1 } }],
  capabilities: { export: null, suggest: false, table_settings: { allowed: true } },
  table_settings: read().effective,
}) as unknown as ListMeta

const text = (v: unknown) => String(v ?? '').toLowerCase()
function list(spec: QuerySpec): Page<Job> {
  work()
  const q = spec.search?.trim().toLowerCase()
  const hit = jobs.filter((j) => (!q || j.name.toLowerCase().includes(q)) && [...(spec.filters ?? []), ...(spec.scope ?? [])].every((f) => {
    const v = text((j as unknown as Record<string, unknown>)[f.field])
    const vs = (Array.isArray(f.value) ? f.value : [f.value]).map(text)
    if (f.op === 'eq' || f.op === 'in') return vs.includes(v)
    if (f.op === 'ne' || f.op === 'not_in') return !vs.includes(v)
    if (f.op === 'contains') return vs.some((x) => v.includes(x))
    return true
  }))
  const start = (spec.page - 1) * spec.pageSize
  return { items: hit.slice(start, start + spec.pageSize).map((j) => ({ ...j })), total: hit.length }
}

/** The jobs list resource (ListPage's contract: list, count, meta). */
export const jobsClient = {
  basePath: '/gallery/jobs',
  list: async (spec: QuerySpec) => { await pause(); return list(spec) },
  count: async () => ({ total: jobs.length }),
  meta: async () => { await pause(40); return meta() },
}
