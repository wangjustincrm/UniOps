import { useState } from 'react'
import { Badge } from '../primitives/shell'
import { DateRangeField, type DateRangeValue } from '../primitives/DateRangeField'
import { FacetFilter } from '../primitives/FacetFilter'
import { Kbd } from '../primitives/Kbd'
import { Text } from '../primitives/Text'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import type { Filter, Page, QuerySpec } from '../resource/querySpec'
import { createResourceClient, type HttpClient } from '../resource/ResourceClient'
import { AuditLogSheet, type AuditLogDetailShape } from './AuditLogSheet'
import { ListPage, type ListResource } from './ListPage'

/** A saved request or background scope, as the Requests list gives it (audit-log note §3.4). */
export interface AuditLogRow {
  /** A number for the list's row key (from the UUID); `uuid` is the log's real id. */
  id: number
  uuid: string
  kind: string
  name: string | null
  correlation_id: string
  user_name: string | null
  impersonator_name: string | null
  role: string | null
  client_ip: string | null
  http_method: string | null
  route: string | null
  http_status: number | null
  execution_time: string
  execution_duration_ms: number | null
  error_code: string | null
  has_exception: boolean
  entity_changes: number
}

export interface AuditLogClient {
  requests: ListResource<AuditLogRow>
  detail: (uuid: string) => Promise<AuditLogDetailShape>
}

// The logs' ids are UUIDs; the list keys rows by a number made from the UUID (its first 48 bits: never collides in
// practice), and opens a log by its UUID.
const rowId = (uuid: string) => parseInt(uuid.replace(/-/g, '').slice(0, 12), 16)

/** The base's audit log endpoints (uniops_base.audit_log) over a module's HttpClient. */
export function createAuditLogClient(http: HttpClient, basePath = '/audit-logs'): AuditLogClient {
  const raw = createResourceClient<AuditLogRow & { id: unknown }, never>(http, basePath)
  return {
    requests: {
      basePath: raw.basePath,
      meta: raw.meta,
      list: async (spec: QuerySpec): Promise<Page<AuditLogRow>> => {
        const page = await raw.list(spec)
        return { ...page, items: page.items.map((r) => ({ ...r, uuid: String(r.id), id: rowId(String(r.id)) })) }
      },
    },
    detail: (uuid) => http.get<AuditLogDetailShape>(`${basePath}/${uuid}/detail`),
  }
}

const col = columnsOf<AuditLogRow>()
const KINDS = ['request', 'job', 'outbox', 'intake', 'cli'].map((value) => ({ value }))
const METHODS = ['POST', 'PUT', 'PATCH', 'DELETE', 'GET'].map((value) => ({ value }))
const OUTCOMES = [{ value: 'failed', label: 'Failed (4xx / 5xx)' }, { value: 'exception', label: 'Has an exception' },
  { value: 'login_as', label: 'Login-as' }]

const columns: ColumnDef<AuditLogRow, unknown>[] = [
  col.datetime('execution_time', 'Time'),
  { accessorKey: 'kind', header: 'Kind', cell: ({ row: { original: r } }) => <Badge variant="neutral">{r.kind}</Badge> },
  { accessorKey: 'route', header: 'What', cell: ({ row: { original: r } }) => (
    <Text wrap="clamp2">{r.kind === 'request' ? `${r.http_method ?? ''} ${r.route ?? ''}` : r.name ?? ''}</Text>
  ) },
  { accessorKey: 'user_name', header: 'User', cell: ({ row: { original: r } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>{r.user_name ?? 'system'}</span>
      {r.impersonator_name && <Badge variant="warning">Login-as by {r.impersonator_name}</Badge>}
    </span>
  ) },
  { accessorKey: 'http_status', header: 'Status', cell: ({ row: { original: r } }) => r.http_status == null ? ''
    : <Badge variant={r.http_status >= 500 ? 'danger' : r.http_status >= 400 ? 'warning' : 'success'}>{r.http_status}</Badge> },
  col.text('error_code', 'Error'),
  col.number('execution_duration_ms', 'Duration (ms)'),
  col.number('entity_changes', 'Changes'),
  col.text('correlation_id', 'Correlation id'),
]

/** The toolbar's quick filters (dates and facets) as the list's own filters. */
function quickFilters(dates: DateRangeValue, kinds: string[], methods: string[], outcome: string[]): Filter[] {
  const f: Filter[] = []
  if (dates.from) f.push({ field: 'execution_time', op: 'between', value: [dates.from, `${dates.to ?? dates.from}T23:59:59`] })
  if (kinds.length) f.push({ field: 'kind', op: 'in', value: kinds })
  if (methods.length) f.push({ field: 'http_method', op: 'in', value: methods })
  if (outcome.includes('failed')) f.push({ field: 'http_status', op: 'gte', value: '400' })
  if (outcome.includes('exception')) f.push({ field: 'has_exception', op: 'eq', value: 'true' })
  if (outcome.includes('login_as')) f.push({ field: 'login_as', op: 'eq', value: 'true' })
  return f
}

/** Audit log (as in ABP Pro): every saved request and background scope — who (and who
 *  through Login-as), what, when, how long, the outcome — opened with its actions and the changes it made. An
 *  administrator's screen: needs `audit.requests.read` (the app's menu says so); never exported. */
export function AuditLogPage({ client }: { client: AuditLogClient }) {
  const [dates, setDates] = useState<DateRangeValue>({ from: null, to: null })
  const [kinds, setKinds] = useState<string[]>([])
  const [methods, setMethods] = useState<string[]>([])
  const [outcome, setOutcome] = useState<string[]>([])
  const [opened, setOpened] = useState<string | null>(null)
  const toolbar = (
    <>
      <DateRangeField value={dates} onChange={setDates} label="When" />
      <FacetFilter title="Kind" options={KINDS} selected={kinds} onChange={setKinds} />
      <FacetFilter title="Method" options={METHODS} selected={methods} onChange={setMethods} />
      <FacetFilter title="Outcome" options={OUTCOMES} selected={outcome} onChange={setOutcome} />
    </>
  )
  const filters = quickFilters(dates, kinds, methods, outcome)
  return (
    <>
      <ListPage<AuditLogRow> key={JSON.stringify(filters)} resource={client.requests} title="Audit log" columns={columns}
        fixed={filters.length ? filters : undefined} toolbar={() => toolbar} onRowClick={(r) => setOpened(r.uuid)}
        emptyTitle="Nothing recorded yet" />
      <Text as="p" size="xs" tone="soft" className="mt-2">In an open entry, <Kbd>Esc</Kbd> closes it.</Text>
      <AuditLogSheet id={opened} load={client.detail} open={opened !== null} onOpenChange={(o) => { if (!o) setOpened(null) }} />
    </>
  )
}
