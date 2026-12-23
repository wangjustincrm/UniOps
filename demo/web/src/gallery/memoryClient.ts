// In-memory back ends for the gallery: a list resource (companies), its saved views, an audit-log reader and a tree.
// They answer as the platform's server would (list contract, /meta, actions, history), over arrays in this module;
// nothing goes over the network.
import {
  createResourceClient, createViewsClient,
  type ActionOut, type ActionRunBody, type AuditChangeEntry, type AuditChangeRow, type AuditLogClient, type HealthClient, type AuditLogDetailShape, type AuditLogRow, type Filter, type ListMeta, type ListCapabilities,
  type Page, type QuerySpec, type TreeClient, type TreeNode, type FoundNode, type PathPart,
} from '@uniops/base-ui'

// ── types the library does not export by name ────────────────────────────────
export type MemoryClient<R, C, U> = ReturnType<typeof createResourceClient<R, C, U>>
type AuditEntry = Awaited<ReturnType<MemoryClient<Company, CompanyInput, CompanyInput>['history']>>[number]
type ViewsClient = ReturnType<typeof createViewsClient>
type SavedView = Awaited<ReturnType<ViewsClient['list']>>[number]
type FieldMeta = ListMeta['fields'][number]
type TreeMeta = Awaited<ReturnType<TreeClient['meta']>>

const pause = (ms = 120) => new Promise<void>((res) => setTimeout(res, ms))

/** A refusal in the platform's error shape ({error: {code, message}}), so errorText and errorMessages read it. */
class Refused extends Error {
  body: { error: { code: string; message: string; details: Record<string, unknown> } }
  constructor(code: string, message: string) {
    super(message)
    this.body = { error: { code, message, details: {} } }
  }
}
const notHere = (what: string): never => { throw new Refused('gallery.not_available', `${what} is not in the gallery`) }

// ── the data ─────────────────────────────────────────────────────────────────

export const COMPANY_STATUSES = ['Active', 'On hold', 'Prospect'] as const
export const CITIES = ['Toronto', 'Montreal', 'Vancouver', 'Calgary', 'Ottawa', 'Halifax', 'Winnipeg'] as const

export interface Company {
  id: number
  code: string
  name: string
  city: string
  status: string
  credit_limit: string
  currency: string
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
type Editable = 'code' | 'name' | 'city' | 'status' | 'credit_limit' | 'currency' | 'active'
export type CompanyInput = Pick<Company, Editable>

const WORDS_A = ['Maple', 'Northern', 'Pacific', 'Atlantic', 'Prairie', 'Summit', 'Harbour', 'Cedar', 'Granite', 'Lakeshore']
const WORDS_B = ['Foods', 'Logistics', 'Dairy', 'Packaging', 'Trading', 'Farms', 'Supply', 'Distributors']
const PEOPLE = ['Dana Clarke', 'Sam Patel', 'Lee Martin', 'Robin Tremblay']

function seed(): Company[] {
  return Array.from({ length: 60 }, (_, i): Company => {
    const day = new Date(Date.UTC(2026, 0, 5, 14, 30) + i * 5 * 86_400_000)
    const edited = i % 3 === 0
    return {
      id: i + 1,
      code: `C-${1001 + i}`,
      name: `${WORDS_A[i % WORDS_A.length]} ${WORDS_B[(i * 3) % WORDS_B.length]}${i >= 40 ? ' Ltd' : ''}`,
      city: CITIES[(i * 5) % CITIES.length],
      status: i % 7 === 3 ? 'On hold' : i % 5 === 4 ? 'Prospect' : 'Active',
      credit_limit: (((i * 37) % 20 + 1) * 2500).toFixed(2),
      currency: i % 4 === 1 ? 'USD' : 'CAD',
      active: i % 11 !== 10,
      version: edited ? 2 : 1,
      created_at: day.toISOString(),
      created_by_name: PEOPLE[i % PEOPLE.length],
      updated_at: edited ? new Date(day.getTime() + 3 * 86_400_000).toISOString() : null,
      updated_by_name: edited ? PEOPLE[(i + 1) % PEOPLE.length] : null,
    }
  })
}

const rows: Company[] = seed()
const audit = new Map<number, AuditEntry[]>()
let auditId = 1
const ME = 'Gallery User'

function auditOf(c: Company): AuditEntry[] {
  let list = audit.get(c.id)
  if (!list) {
    list = [{ id: auditId++, at: c.created_at, user_name: c.created_by_name, action: 'create', before: null, after: { code: c.code, name: c.name }, reason: null }]
    if (c.updated_at) {
      list.unshift({ id: auditId++, at: c.updated_at, user_name: c.updated_by_name ?? ME, action: 'update',
        before: { credit_limit: (Number(c.credit_limit) - 2500).toFixed(2) }, after: { credit_limit: c.credit_limit }, reason: 'Annual credit review' })
    }
    audit.set(c.id, list)
  }
  return list
}
function record(c: Company, action: AuditEntry['action'], before: Record<string, unknown> | null, after: Record<string, unknown> | null, reason: string | null = null) {
  auditOf(c).unshift({ id: auditId++, at: new Date().toISOString(), user_name: ME, action, before, after, reason })
}

// ── the list contract: filters, search, sort, groups, totals ────────────────

const values = (v: Filter['value']): string[] => (v === null ? [] : Array.isArray(v) ? v.map((x) => x ?? '') : [String(v)])
const lower = (v: unknown) => String(v ?? '').toLowerCase()

function compareValues(a: unknown, b: unknown, type: FieldMeta['type']): number {
  if (type === 'number') return Number(a) - Number(b)
  if (type === 'datetime' || type === 'date') return Date.parse(String(a)) - Date.parse(String(b))
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' })
}

function matches(row: Record<string, unknown>, f: Filter, type: FieldMeta['type']): boolean {
  const v = row[f.field]
  const vs = values(f.value)
  const empty = v === null || v === undefined || v === ''
  switch (f.op) {
    case 'is_null': return empty
    case 'not_null': return !empty
    case 'eq': case 'in': return vs.some((x) => lower(v) === x.toLowerCase())
    case 'ne': case 'not_in': return !vs.some((x) => lower(v) === x.toLowerCase())
    case 'contains': return vs.some((x) => lower(v).includes(x.toLowerCase()))
    case 'not_contains': return !vs.some((x) => lower(v).includes(x.toLowerCase()))
    case 'starts_with': return vs.some((x) => lower(v).startsWith(x.toLowerCase()))
    case 'ends_with': return vs.some((x) => lower(v).endsWith(x.toLowerCase()))
    case 'gt': return !empty && compareValues(v, vs[0], type) > 0
    case 'gte': return !empty && compareValues(v, vs[0], type) >= 0
    case 'lt': return !empty && compareValues(v, vs[0], type) < 0
    case 'lte': return !empty && compareValues(v, vs[0], type) <= 0
    case 'between': case 'range': {
      const [low, high] = (f.value ?? [null, null]) as [string | null, string | null]
      return !empty && (!low || compareValues(v, low, type) >= 0) && (!high || compareValues(v, high, type) <= 0)
    }
    default: return true
  }
}

const SEARCHED = ['code', 'name', 'city'] as const

function select(all: Company[], spec: Pick<QuerySpec, 'search' | 'filters' | 'scope'>, fields: FieldMeta[]): Company[] {
  const typeOf = (name: string) => fields.find((f) => f.name === name)?.type ?? 'text'
  const q = spec.search?.trim().toLowerCase()
  const filters = [...(spec.filters ?? []), ...(spec.scope ?? [])]
  // Different fields are AND; several filters on one field (the search panel) are AND too.
  return all.filter((r) => (!q || SEARCHED.some((k) => lower(r[k]).includes(q)))
    && filters.every((f) => matches(r as unknown as Record<string, unknown>, f, typeOf(f.field))))
}

function sumBy(items: Company[]) {
  const by = new Map<string, Company[]>()
  for (const r of items) by.set(r.currency, [...(by.get(r.currency) ?? []), r])
  return [...by].map(([currency, rs]) => ({
    currency, count: rs.length, sums: { credit_limit: rs.reduce((n, r) => n + Number(r.credit_limit), 0).toFixed(2) },
  }))
}

function page(all: Company[], spec: QuerySpec, fields: FieldMeta[]): Page<Company> {
  const typeOf = (name: string) => fields.find((f) => f.name === name)?.type ?? 'text'
  const hit = select(all, spec, fields)
  const keys = [...(spec.group ?? []), ...(spec.sort ?? []), { field: 'id' }]
  const sorted = [...hit].sort((a, b) => {
    for (const k of keys) {
      const c = compareValues((a as unknown as Record<string, unknown>)[k.field], (b as unknown as Record<string, unknown>)[k.field], typeOf(k.field))
      if (c) return k.desc ? -c : c
    }
    return 0
  })
  const start = (spec.page - 1) * spec.pageSize
  if (spec.within?.length && spec.group?.length) {  // one group's rows (a grouped list reads each open group so)
    const at = (r: Company, f: string) => (r as unknown as Record<string, unknown>)[f] ?? null
    const inside = sorted.filter((r) => spec.within!.every((v, i) => at(r, spec.group![i].field) === v))
    return { items: inside.slice(start, start + spec.pageSize).map((r) => ({ ...r })), total: inside.length }
  }
  const out: Page<Company> = { items: sorted.slice(start, start + spec.pageSize).map((r) => ({ ...r })), total: hit.length, totals: sumBy(hit) }
  if (spec.group?.length) {
    const groups = new Map<string, { key: (string | number | boolean | null)[]; rows: Company[] }>()
    for (const r of sorted) {
      const key = spec.group.map((g) => (r as unknown as Record<string, string | number | boolean | null>)[g.field] ?? null)
      const id = JSON.stringify(key)
      groups.set(id, { key, rows: [...(groups.get(id)?.rows ?? []), r] })
    }
    out.groups = [...groups.values()].map((g) => ({ key: g.key, count: g.rows.length, totals: sumBy(g.rows) }))
  }
  return out
}

/** The list's query as an action's "all matching" sends it (the list's query string), back to a spec. */
function specFromQuery(query: string): QuerySpec {
  const p = new URLSearchParams(query)
  const split = (s: string) => s.split(/(?<!\\)\|/).map((x) => x.replace(/\\\|/g, '|').replace(/\\\\/g, '\\'))
  const filterOf = (raw: string): Filter => {
    const [field, op, ...rest] = raw.split(':')
    const value = rest.join(':')
    if (op === 'between' || op === 'range') {
      const [low, high] = value.split('..')
      return { field, op, value: [low || null, high || null] }
    }
    return { field, op: op as Filter['op'], value: split(value) }
  }
  return { page: 1, pageSize: 10_000, search: p.get('search') ?? undefined, filters: p.getAll('filter').map(filterOf), scope: p.getAll('scope').map(filterOf) }
}

// ── /meta ────────────────────────────────────────────────────────────────────

const TEXT_OPS: FieldMeta['operators'] = ['contains', 'not_contains', 'starts_with', 'ends_with', 'eq', 'ne', 'in', 'not_in', 'is_null', 'not_null']
const field = (name: string, label: string, type: FieldMeta['type'], more: Partial<FieldMeta> = {}): FieldMeta => ({
  name, label, type, enum_values: [], filterable: true, sortable: true, groupable: false, in_row: true,
  operators: type === 'text' ? TEXT_OPS : type === 'enum' ? ['in', 'not_in', 'eq', 'ne']
    : type === 'number' ? ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'between', 'is_null']
      : type === 'bool' ? ['eq', 'ne'] : ['gte', 'lte', 'gt', 'lt', 'between', 'is_null'],
  ...more,
})

const FIELDS: FieldMeta[] = [
  field('code', 'Code', 'text', { suggestable: true, group: 'Company' }),
  field('name', 'Name', 'text', { suggestable: true, group: 'Company' }),
  field('city', 'City', 'enum', { enum_values: [...CITIES], groupable: true, group: 'Company' }),
  field('status', 'Status', 'enum', { enum_values: [...COMPANY_STATUSES], groupable: true, group: 'Company' }),
  field('credit_limit', 'Credit limit', 'number', { summable: true, money: true, currency_field: 'currency', group: 'Credit' }),
  field('currency', 'Currency', 'enum', { enum_values: ['CAD', 'USD'], groupable: true, group: 'Credit' }),
  field('active', 'Active', 'bool', { group: 'Record' }),
  field('created_at', 'Created', 'datetime', { group: 'Record' }),
  field('updated_at', 'Updated', 'datetime', { group: 'Record' }),
]

export const COMPANY_ACTIONS: ListCapabilities['actions'] = [
  { id: 'hold', allowed: true, label: 'Put on hold', bulk: true },
  { id: 'release', allowed: true, label: 'Release hold', bulk: true },
]

const META: ListMeta = {
  version: 1,
  fields: FIELDS,
  searchable: true,
  default_sort: ['name'],
  groups: ['Company', 'Credit', 'Record'],
  views: [
    { key: 'all', name: 'All companies', state: { version: 1, sort: [{ field: 'name' }] } },
    { key: 'on-hold', name: 'On hold', state: { version: 1, filters: [{ field: 'status', op: 'in', value: ['On hold'] }] } },
    { key: 'by-city', name: 'By city', state: { version: 1, group: [{ field: 'city' }], sort: [{ field: 'name' }] } },
  ],
  capabilities: { export: null, suggest: true, history: true, actions: COMPANY_ACTIONS },
}

// ── the resource client ──────────────────────────────────────────────────────

const find = (id: number): Company => rows.find((r) => r.id === id) ?? notHere(`Company #${id}`)
const changed = (before: Company, data: Partial<CompanyInput>) => {
  const keys = (Object.keys(data) as (keyof CompanyInput)[]).filter((k) => before[k] !== data[k])
  return {
    before: Object.fromEntries(keys.map((k) => [k, before[k]])),
    after: Object.fromEntries(keys.map((k) => [k, data[k]])),
  }
}

function runAction(actionId: string, body: ActionRunBody): ActionOut {
  if (actionId !== 'hold' && actionId !== 'release') notHere(`The action "${actionId}"`)
  const target = body.ids
    ? Object.entries(body.ids).map(([id, version]) => ({ row: find(Number(id)), version }))
    : select(rows, specFromQuery(body.query ?? ''), FIELDS).map((row) => ({ row, version: row.version as number | null }))
  const results = target.map(({ row, version }) => {
    if (version != null && version !== row.version) return { id: row.id, status: 'skipped' as const, reason: 'Changed by someone else since you opened it', code: 'entity.stale' }
    const fits = actionId === 'hold' ? row.status !== 'On hold' : row.status === 'On hold'
    if (!fits) return { id: row.id, status: 'skipped' as const, reason: actionId === 'hold' ? 'Already on hold' : 'Not on hold' }
    if (!body.dry_run) {
      const before = { status: row.status }
      row.status = actionId === 'hold' ? 'On hold' : 'Active'
      row.version += 1
      row.updated_at = new Date().toISOString()
      row.updated_by_name = ME
      record(row, 'update', before, { status: row.status }, body.reason ?? null)
    }
    return { id: row.id, status: 'done' as const, version: row.version }
  })
  const count = (s: 'done' | 'skipped' | 'failed') => results.filter((r) => r.status === s).length
  return { action: actionId, dry_run: !!body.dry_run, results, counts: { done: count('done'), skipped: count('skipped'), failed: count('failed') } }
}

/** Companies, in memory: every read and write the CRUD pages make, on the array above. */
export const companiesClient: MemoryClient<Company, CompanyInput, CompanyInput> = {
  basePath: '/gallery/companies',
  async list(spec) { await pause(); return page(rows, spec, FIELDS) },
  async count(spec) { await pause(60); return { total: select(rows, spec, FIELDS).length } },
  async meta() { await pause(60); return META },
  async suggest(name, query) {
    const q = query.toLowerCase()
    return [...new Set(rows.map((r) => String((r as unknown as Record<string, unknown>)[name] ?? '')))].filter((v) => v.toLowerCase().includes(q)).slice(0, 10)
  },
  async get(id) { await pause(60); return { ...find(id) } },
  async create(data) {
    await pause()
    if (rows.some((r) => r.code.toLowerCase() === data.code.toLowerCase())) throw new Refused('company.code_taken', `The code ${data.code} is taken`)
    const now = new Date().toISOString()
    const row: Company = { ...data, id: Math.max(0, ...rows.map((r) => r.id)) + 1, version: 1, created_at: now, created_by_name: ME, updated_at: null, updated_by_name: null }
    rows.push(row)
    record(row, 'create', null, { ...data })
    return { ...row }
  },
  async update(id, data, version) {
    await pause()
    const row = find(id)
    if (version !== undefined && version !== row.version) throw new Refused('entity.stale', 'Someone else changed this company; it shows their change now')
    const { before, after } = changed(row, data)
    Object.assign(row, data, { version: row.version + 1, updated_at: new Date().toISOString(), updated_by_name: ME })
    if (Object.keys(after).length) record(row, 'update', before, after)
    return { ...row }
  },
  async deactivate(id) {
    await pause()
    const row = find(id)
    row.active = false
    row.version += 1
    record(row, 'update', { active: true }, { active: false }, 'Deactivated')
    return { ...row }
  },
  exportPath: () => '',
  exportCsv: async () => notHere('Export'),
  importCsv: async () => notHere('CSV import'),
  async action(actionId, body) { await pause(); return runAction(actionId, body) },
  async history(id) { await pause(); return auditOf(find(id)).map((e) => ({ ...e })) },
  reveal: async () => notHere('Reveal'),
}

/** The first n companies, as rows already in memory (LocalTable, RecordSheet samples). */
export const someCompanies = (n: number): Company[] => rows.slice(0, n).map((r) => ({ ...r }))

// ── saved views ──────────────────────────────────────────────────────────────

const views: SavedView[] = []
let viewId = 1
const view = (id: number) => views.find((v) => v.id === id) ?? notHere(`View #${id}`)

/** The signed-in person's saved views, in memory (ViewsProvider). */
export const memoryViews: ViewsClient = {
  list: async (resource) => views.filter((v) => v.resource === resource).map((v) => ({ ...v })),
  create: async (resource, name, state) => {
    const v: SavedView = { id: viewId++, resource, name, state, is_default: false, sort: views.length, version: 1, stale: false }
    views.push(v)
    return { ...v }
  },
  update: async (id, data) => { const v = view(id); Object.assign(v, data, { version: v.version + 1 }); return { ...v } },
  remove: async (id) => { views.splice(views.indexOf(view(id)), 1) },
  setDefault: async (id, on) => {
    const v = view(id)
    for (const o of views) if (o.resource === v.resource) o.is_default = false
    v.is_default = on
    v.version += 1
    return { ...v }
  },
}

// ── an audit log (AuditLogSheet) ─────────────────────────────────────────────

/** One request's audit log, as the server's audit-log API would give it. */
export async function loadAuditLog(id: string): Promise<AuditLogDetailShape> {
  await pause()
  return {
    id, kind: 'request', correlation_id: '8f2c1e0a-gallery', user_name: 'Dana Clarke', role: 'Finance',
    client_ip: '10.0.0.24', browser_info: 'Firefox 133 on Windows', http_method: 'PUT', url: '/companies/3?version=2',
    route: '/companies/{id}', http_status: 200, execution_time: '2026-12-01T14:32:05Z', execution_duration_ms: 84,
    actions: [{ id: 1, service_name: 'CompanyService', method_name: 'update', parameters: { id: 3, credit_limit: '15000.00' }, execution_time: '2026-12-01T14:32:05Z' }],
    changes: [{
      id: 1, at: '2026-12-01T14:32:05Z', user_name: 'Dana Clarke', action: 'update', entity: 'Company', entity_id: '3',
      before: { credit_limit: '10000.00', status: 'On hold', name: 'Pacific Trading' },
      after: { credit_limit: '15000.00', status: 'Active', name: 'Pacific Trading' }, reason: 'Annual credit review',
    }],
  }
}

// The Requests list of an audit log (AuditLogPage): two saved requests, one made through Login-as; each opens the
// entry above.
const AUDIT_ROWS: AuditLogRow[] = [
  { id: 1, uuid: 'gallery-1', kind: 'request', name: null, correlation_id: '8f2c1e0a-gallery', user_name: 'Dana Clarke',
    impersonator_name: null, role: 'Finance', client_ip: '10.0.0.24', http_method: 'PUT', route: '/companies/{id}',
    http_status: 200, execution_time: '2026-12-01T14:32:05Z', execution_duration_ms: 84, error_code: null,
    has_exception: false, entity_changes: 1 },
  { id: 2, uuid: 'gallery-2', kind: 'request', name: null, correlation_id: '9a7b3c1d-gallery', user_name: 'Sam Ortiz',
    impersonator_name: 'Dana Clarke', role: 'Sales', client_ip: '10.0.0.24', http_method: 'POST', route: '/companies',
    http_status: 403, execution_time: '2026-12-01T15:02:41Z', execution_duration_ms: 9, error_code: 'auth.forbidden',
    has_exception: false, entity_changes: 0 },
]
// The Changes list: one record still there (linked where the app has its page), one deleted, one made through Login-as.
const CHANGE_ROWS: AuditChangeRow[] = [
  { id: 1, at: '2026-12-01T14:32:05Z', user_name: 'Dana Clarke', impersonator_name: null, action: 'update', entity: 'companies',
    entity_id: '3', reason: 'Annual credit review', audit_log_id: null, record_type: 'demo.company', record_type_label: 'Company',
    record_title: 'Pacific Trading', record: { type: 'demo.company', key: 3 }, record_state: 'open' },
  { id: 2, at: '2026-12-01T15:10:00Z', user_name: 'Dana Clarke', impersonator_name: null, action: 'delete', entity: 'companies',
    entity_id: '5', reason: null, audit_log_id: null, record_type: 'demo.company', record_type_label: 'Company',
    record_title: '#5', record: null, record_state: 'deleted' },
  { id: 3, at: '2026-12-01T15:02:41Z', user_name: 'Sam Ortiz', impersonator_name: 'Dana Clarke', action: 'create',
    entity: 'companies', entity_id: '6', reason: null, audit_log_id: null, record_type: 'demo.company',
    record_type_label: 'Company', record_title: 'Harbor Retail', record: { type: 'demo.company', key: 6 }, record_state: 'open' },
]
const CHANGES_META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
  record_types: [{ entity: 'companies', label: 'Company' }] }
export const galleryAuditLog: AuditLogClient = {
  changes: {
    basePath: '/gallery/audit-changes',
    meta: async (): Promise<ListMeta> => CHANGES_META as unknown as ListMeta,
    list: async () => { await pause(); return { items: CHANGE_ROWS, total: CHANGE_ROWS.length } },
  },
  change: async (id: number): Promise<AuditChangeEntry> => {
    await pause()
    const row = CHANGE_ROWS.find((r) => r.id === id) ?? CHANGE_ROWS[0]
    return { ...row, before: row.action === 'create' ? null : { credit_limit: '10000.00', status: 'On hold' },
      after: row.action === 'delete' ? null : { credit_limit: '15000.00', status: 'Active' }, withheld: 1 }
  },
  requests: {
    basePath: '/gallery/audit-logs',
    meta: async (): Promise<ListMeta> => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }) as unknown as ListMeta,
    list: async () => { await pause(); return { items: AUDIT_ROWS, total: AUDIT_ROWS.length } },
  },
  detail: loadAuditLog,
  // the Security tab (audit.security.read): a refusal, an account linked by an administrator (its detail fills the
  // sheet) and a sign-in, enough to show the words, the levels and the sheet
  security: {
    basePath: '/gallery/audit-security',
    meta: async (): Promise<ListMeta> => CHANGES_META as unknown as ListMeta,
    list: async () => {
      await pause()
      const items = [
        { id: 3, at: '2026-12-01T15:20:00Z', level: 'WARNING' as const, action: 'sign_in_account_linked',
          text: 'Lee Martin linked an account at https://sign-in.example.com to Dana Clarke', user_name: 'Lee Martin', role: null, permission: null,
          route: '/identity/users/2/sign-in-accounts', client_ip: '10.10.1.3', correlation_id: 'g-3',
          detail: { target_name: 'Dana Clarke', target_user_id: 'u-dana', issuer: 'https://sign-in.example.com', subject: 'dana.clarke',
            reason: 'Replacement account after the lost phone' } },
        { id: 2, at: '2026-12-01T15:12:00Z', level: 'WARNING' as const, action: 'permission_denied', text: 'refused: Sam Ortiz needs companies.manage',
          user_name: 'Sam Ortiz', role: null, permission: 'companies.manage', route: '/companies', client_ip: '10.10.1.7', correlation_id: 'g-2', detail: null },
        { id: 1, at: '2026-12-01T15:00:00Z', level: 'INFO' as const, action: 'login_succeeded', text: 'Dana Clarke signed in',
          user_name: 'Dana Clarke', role: null, permission: null, route: null, client_ip: '10.10.1.5', correlation_id: 'g-1', detail: null },
      ]
      return { items, total: items.length }
    },
  },
}

// ── a tree (TreeView, TreePicker, TreePage) ──────────────────────────────────

type MemoryNode = TreeNode & { name: string }
const tree: MemoryNode[] = []
let nodeId = 1
function addNode(parent: number | null, kind: string, name: string, code: string | null = null, auto = false): MemoryNode {
  const depth = parent === null ? 1 : (tree.find((n) => n.id === parent)!.depth + 1)
  const n: MemoryNode = { id: nodeId++, parent_id: parent, depth, version: 1, kind, name, code, active: true, auto_created: auto, child_count: 0 }
  tree.push(n)
  return n
}
const retail = addNode(null, 'channel', 'Retail')
const food = addNode(null, 'channel', 'Food service')
addNode(null, 'channel', 'Online')
const loblaws = addNode(retail.id, 'account', 'Loblaws')
const sobeys = addNode(retail.id, 'account', 'Sobeys')
addNode(retail.id, 'account', 'Metro')
addNode(loblaws.id, 'region', 'Ontario', 'ON')
addNode(loblaws.id, 'region', 'Quebec', 'QC')
addNode(sobeys.id, 'region', 'Nova Scotia', 'NS')
addNode(sobeys.id, 'region', 'Alberta', 'AB', true)
addNode(food.id, 'account', 'Sysco')
addNode(food.id, 'account', 'Gordon Food Service', null, true)

const TREE_META: TreeMeta = {
  kinds: { channel: [''], account: ['channel'], region: ['account'] },
  kind_order: ['channel', 'account', 'region'],
  coded: { region: ['ON', 'QC', 'NS', 'AB', 'BC', 'MB'] },
}

const childrenOf = (parent: number | null) => tree.filter((n) => n.parent_id === parent)
const withCounts = (n: MemoryNode): MemoryNode => ({ ...n, child_count: childrenOf(n.id).length })
const nodeOf = (id: number) => tree.find((n) => n.id === id) ?? notHere(`Node #${id}`)
function pathOf(id: number): PathPart[] {
  const out: PathPart[] = []
  for (let n: MemoryNode | undefined = nodeOf(id); n; n = n.parent_id === null ? undefined : nodeOf(n.parent_id)) out.unshift({ id: n.id, name: n.name })
  return out
}
const found = (n: MemoryNode): FoundNode => ({ ...withCounts(n), path: pathOf(n.id) })
const bump = (n: MemoryNode) => { n.version = (n.version ?? 0) + 1; return withCounts(n) }

/** Customer groups as a tree, in memory: channels › accounts › regions (the TreeClient contract). */
export const groupsTree: TreeClient = {
  meta: async () => TREE_META,
  children: async (parent) => { await pause(); return childrenOf(parent).map(withCounts) },
  search: async (q, opts) => {
    await pause()
    const needle = q.trim().toLowerCase()
    return tree.filter((n) => (opts?.autoCreated === undefined || n.auto_created === opts.autoCreated)
      && (!needle || n.name.toLowerCase().includes(needle))).slice(0, opts?.limit ?? 30).map(found)
  },
  paths: async (ids) => Object.fromEntries(ids.map((id) => [String(id), pathOf(id)])),
  add: async (body) => { await pause(); return withCounts(addNode(body.parent_id, body.kind, body.name ?? body.code ?? 'New node', body.code ?? null)) },
  rename: async (id, version, body) => {
    const n = nodeOf(id)
    if (version !== null && version !== n.version) throw new Refused('entity.stale', 'Someone else changed this node')
    if (body.name !== undefined) n.name = body.name
    if (body.code !== undefined) n.code = body.code
    return bump(n)
  },
  move: async (id, parentId) => { const n = nodeOf(id); n.parent_id = parentId; n.depth = parentId === null ? 1 : nodeOf(parentId).depth + 1; return bump(n) },
  deactivate: async (id) => { const n = nodeOf(id); n.active = false; return bump(n) },
  activate: async (id) => { const n = nodeOf(id); n.active = true; return bump(n) },
  reviewed: async (id) => { const n = nodeOf(id); n.auto_created = false; return bump(n) },
}

// Health (HealthPage): a made-up read, as GET /system/health gives it (uniops_base/health.py).
export const galleryHealth: HealthClient = {
  read: async () => ({
    result: 'WARNING', checked_at: '2026-12-18T17:00:00Z', app: 'gallery',
    checks: [
      { key: 'pdf', label: 'PDF', result: 'PASSED', detail: 'Chinese text prints (embedded font)', count: null },
      { key: 'data_scope', label: 'Data scope', result: 'WARNING', count: 2,
        detail: '2 statements on scoped records ran with no data scope since the start (at reports.py:41)' },
      { key: 'core_bypass', label: 'Reads around the data rules', result: 'PASSED', detail: 'none', count: 0 },
      { key: 'broken_rules', label: 'Broken data rules', result: 'WARNING', count: 1,
        detail: "contacts.contact · read: the field 'segment' is no longer offered — they deny until fixed" },
      { key: 'expired_rules', label: 'Data rules expired over 30 days ago', result: 'PASSED', detail: 'none', count: 0 },
      { key: 'background', label: 'Background tasks', result: 'PASSED', detail: '2 seen, none failed', count: 0 },
      { key: 'outbox', label: 'Outgoing sends', result: 'NOT_APPLICABLE', detail: 'This app has no outbox', count: null },
      { key: 'jobs', label: 'Scheduled jobs', result: 'PASSED', detail: '1 job, its last run succeeded', count: 0 },
      { key: 'connections', label: 'Connections', result: 'WARNING', detail: '1 login refused (latched)', count: 1 },
      { key: 'files', label: 'Files', result: 'PASSED', detail: 'none failed, none waiting over 60 min', count: 0 },
    ],
    features: [{ name: 'IDENTITY_IMPERSONATION', value: 'on' }],
    switches: [{ name: 'SIGN_IN', value: 'set' }, { name: 'WRITES', value: 'off' }],
    secrets_set: ['DATABASE_PASSWORD', 'SESSION_SECRET'],
    tasks: [
      { name: 'idp-backchannel', state: 'running', started_at: '2026-12-18T08:00:00Z', ended_at: null, error_type: null },
      { name: 'idp-forgot-mail', state: 'finished', started_at: '2026-12-18T16:10:00Z', ended_at: '2026-12-18T16:10:01Z', error_type: null },
    ],
    log_levels: [{ logger: '', level: 'INFO' }, { logger: 'gallery', level: 'INFO' }, { logger: 'asyncssh', level: 'WARNING' }],
    last_runs: [
      { id: 2, job: 'connection', scope: '1', trigger: 'SCHEDULE', status: 'SUCCEEDED', started_at: '2026-12-18T16:55:00Z', finished_at: '2026-12-18T16:55:02Z', error: null },
      { id: 1, job: 'connection', scope: '3', trigger: 'MANUAL', status: 'FAILED', started_at: '2026-12-18T16:40:00Z', finished_at: '2026-12-18T16:40:01Z', error: 'The login was refused (user name or password).' },
    ],
  }),
}
