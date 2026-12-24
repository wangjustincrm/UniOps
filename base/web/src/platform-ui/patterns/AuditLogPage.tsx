import { useState } from 'react'
import { Input } from '../primitives/shell'
import { DetailList } from '../primitives/DetailList'
import { Sheet } from '../primitives/Sheet'
import { DateRangeField, type DateRangeValue } from '../primitives/DateRangeField'
import { FacetFilter } from '../primitives/FacetFilter'
import { Kbd } from '../primitives/Kbd'
import { Text } from '../primitives/Text'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import type { Filter, Page, QuerySpec } from '../resource/querySpec'
import { createResourceClient, type HttpClient } from '../resource/ResourceClient'
import { Tabs } from '../primitives/Tabs'
import { formatDateTime } from '../primitives/format'
import './auditHelp'
import { AuditChangesList, type AuditChangeEntry, type AuditChangeRow } from './AuditChanges'
import { AuditLogSheet, type AuditLogDetailShape } from './AuditLogSheet'
import { ListPage, type ListResource } from './ListPage'
import { Mark } from '../primitives/Mark'
import { mark } from '../primitives/markDef'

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

/** One security event (uniops_base.security_log), as the Security tab lists it. */
export interface SecurityLogRow {
  id: number
  at: string
  level: 'INFO' | 'WARNING'
  action: string
  /** The event in words, written by the server. */
  text: string
  user_name: string | null
  role: string | null
  permission: string | null
  route: string | null
  client_ip: string | null
  correlation_id: string | null
  detail: Record<string, unknown> | null
}

export interface AuditLogClient {
  /** The Changes tab (`audit.read`): the changes of records the reader may read. */
  changes: ListResource<AuditChangeRow>
  change: (id: number) => Promise<AuditChangeEntry>
  /** The Requests tab (`audit.requests.read`). */
  requests: ListResource<AuditLogRow>
  detail: (uuid: string) => Promise<AuditLogDetailShape>
  /** The Security tab (`audit.security.read`): refusals, sign-ins, Login-as, filters turned off, start-ups. */
  security: ListResource<SecurityLogRow>
}

// The logs' ids are UUIDs; the list keys rows by a number made from the UUID (its first 48 bits: never collides in
// practice), and opens a log by its UUID.
const rowId = (uuid: string) => parseInt(uuid.replace(/-/g, '').slice(0, 12), 16)

/** The base's audit log endpoints (uniops_base.audit_log) over a module's HttpClient. */
export function createAuditLogClient(http: HttpClient, basePath = '/audit-logs', changesPath = '/audit-changes',
  securityPath = '/audit-security'): AuditLogClient {
  const raw = createResourceClient<AuditLogRow & { id: unknown }, never>(http, basePath)
  const security = createResourceClient<SecurityLogRow, never>(http, securityPath)
  const changes = createResourceClient<AuditChangeRow, never>(http, changesPath)
  return {
    changes: { basePath: changes.basePath, meta: changes.meta, list: changes.list, exportCsv: changes.exportCsv },
    change: (id) => http.get<AuditChangeEntry>(`${changesPath}/${id}`),
    requests: {
      basePath: raw.basePath,
      meta: raw.meta,
      list: async (spec: QuerySpec): Promise<Page<AuditLogRow>> => {
        const page = await raw.list(spec)
        return { ...page, items: page.items.map((r) => ({ ...r, uuid: String(r.id), id: rowId(String(r.id)) })) }
      },
    },
    detail: (uuid) => http.get<AuditLogDetailShape>(`${basePath}/${uuid}/detail`),
    security: { basePath: security.basePath, meta: security.meta, list: security.list },
  }
}

const col = columnsOf<AuditLogRow>()
const KINDS = ['request', 'job', 'outbox', 'intake', 'cli'].map((value) => ({ value }))
const METHODS = ['POST', 'PUT', 'PATCH', 'DELETE', 'GET'].map((value) => ({ value }))
const OUTCOMES = [{ value: 'failed', label: 'Failed (4xx / 5xx)' }, { value: 'exception', label: 'Has an exception' },
  { value: 'login_as', label: 'Login-as' }]

const LOGIN_AS = mark('Login-as', { field: 'login_as', op: 'eq', value: 'true' })
const columns: ColumnDef<AuditLogRow, unknown>[] = [
  col.datetime('execution_time', 'Time'),
  { accessorKey: 'kind', header: 'Kind', cell: ({ row: { original: r } }) => <Mark of="column">{r.kind}</Mark> },
  { accessorKey: 'route', header: 'What', cell: ({ row: { original: r } }) => (
    <Text wrap="clamp2">{r.kind === 'request' ? `${r.http_method ?? ''} ${r.route ?? ''}` : r.name ?? ''}</Text>
  ) },
  { accessorKey: 'user_name', header: 'User', meta: { marks: [LOGIN_AS] }, cell: ({ row: { original: r } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>{r.user_name ?? 'system'}</span>
      {r.impersonator_name && <Mark of={LOGIN_AS} tone="warning">Login-as by {r.impersonator_name}</Mark>}
    </span>
  ) },
  { accessorKey: 'http_status', header: 'Status', cell: ({ row: { original: r } }) => r.http_status == null ? ''
    : <Mark of="column" tone={r.http_status >= 500 ? 'danger' : r.http_status >= 400 ? 'warning' : 'success'}>{r.http_status}</Mark> },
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

/** The Requests tab: every saved request and background scope — who (and who through Login-as), what, when, how
 *  long, the outcome — opened with its actions and the changes it made. */
function RequestsList({ client }: { client: AuditLogClient }) {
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
      <ListPage<AuditLogRow> key={JSON.stringify(filters)} resource={client.requests} title="Requests" columns={columns} help="audit.requests"
        fixed={filters.length ? filters : undefined} toolbar={() => toolbar} onRowClick={(r) => setOpened(r.uuid)}
        emptyTitle="Nothing recorded yet" />
      <Text as="p" size="xs" tone="soft" className="mt-2">In an open entry, <Kbd>Esc</Kbd> closes it.</Text>
      <AuditLogSheet id={opened} load={client.detail} open={opened !== null} onOpenChange={(o) => { if (!o) setOpened(null) }} />
    </>
  )
}

// ── the Security tab ──────────────────────────────────────────────────────────────────────────────────────────────
const ACTIONS: { value: string; label: string }[] = [
  { value: 'permission_denied', label: 'Refused' }, { value: 'login_succeeded', label: 'Signed in' },
  { value: 'login_failed', label: 'Sign-in failed' }, { value: 'logout', label: 'Signed out' },
  { value: 'sessions_revoked', label: 'Sessions ended' }, { value: 'impersonation_started', label: 'Login-as started' },
  { value: 'impersonation_ended', label: 'Login-as ended' }, { value: 'sign_in_account_linked', label: 'Account linked' },
  { value: 'sign_in_account_unlinked', label: 'Account unlinked' }, { value: 'user_email_changed', label: 'E-mail address changed' }, { value: 'starting_set_applied', label: 'Starting set applied' }, { value: 'data_filter_disabled', label: 'Data filter turned off' },
  { value: 'idp_sign_in_succeeded', label: 'Provider sign-in' }, { value: 'idp_sign_in_failed', label: 'Provider sign-in failed' },
  { value: 'idp_client_refused', label: 'Provider refused a client' },
  { value: 'idp_account_locked', label: 'Provider account locked' },
  { value: 'idp_address_locked', label: 'Provider address locked' },
  { value: 'idp_account_unlocked', label: 'Provider account unlocked' },
  { value: 'idp_code_sent', label: 'Provider sign-in code sent' },
  { value: 'idp_session_ended', label: 'Provider session ended' },
  { value: 'idp_backchannel_failed', label: 'Provider sign-out not delivered' },
  { value: 'backchannel_logout_refused', label: 'Sign-out message refused' },
  { value: 'idp_password_expired', label: 'Password expired' },
  { value: 'idp_password_changed', label: 'Password changed' },
  { value: 'idp_password_change_refused', label: 'Password change refused' },
  { value: 'idp_reset_link_sent', label: 'Password link sent' },
  { value: 'idp_reset_completed', label: 'Password set by link' },
  { value: 'idp_reset_link_refused', label: 'Password link not sent' },
  { value: 'idp_key_created', label: 'Signing key published' },
  { value: 'idp_key_dropped', label: 'Signing key dropped' },
  { value: 'idp_key_rotated', label: 'Signing key rotated' },
  { value: 'idp_code_resend_refused', label: 'Provider code resend refused' }, { value: 'server_started', label: 'Server started' },
]
const ACTION_LABEL = Object.fromEntries(ACTIONS.map((a) => [a.value, a.label]))
const LEVELS = [{ value: 'WARNING', label: 'Warning' }, { value: 'INFO', label: 'Information' }]
const sec = columnsOf<SecurityLogRow>()
const securityColumns: ColumnDef<SecurityLogRow, unknown>[] = [
  sec.datetime('at', 'Time'),
  { accessorKey: 'level', header: 'Level', cell: ({ row: { original: r } }) =>
    <Mark of="column" tone={r.level === 'WARNING' ? 'warning' : 'neutral'}>{r.level === 'WARNING' ? 'Warning' : 'Information'}</Mark> },
  { accessorKey: 'action', header: 'What', cell: ({ row: { original: r } }) => ACTION_LABEL[r.action] ?? r.action },
  { accessorKey: 'text', header: 'Event', cell: ({ row: { original: r } }) => <Text wrap="clamp2">{r.text}</Text> },
  { accessorKey: 'user_name', header: 'Person', cell: ({ row: { original: r } }) => r.user_name ?? '—' },
  sec.text('client_ip', 'IP'),
]

/** A detail's key as a line's label: "by" → "By", "client_ip" → "Client ip". */
const label = (k: string) => { const t = k.replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1) }

/** A value of the detail, as a line a person reads (lists joined, objects as their own key: value pairs). */
function shown(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (Array.isArray(v)) return v.length ? v.map(shown).join(', ') : 'none'
  if (typeof v === 'boolean') return v ? 'on' : 'off'
  if (typeof v === 'object') return Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k}: ${shown(x)}`).join('; ')
  return String(v)
}

/** The Security tab: what was refused, who signed in or out, Login-as, data filters turned off, what each start ran
 *  with — filtered by level, what, person and time; an event opens with its detail as key / value lines. */
function SecurityList({ resource }: { resource: ListResource<SecurityLogRow> }) {
  const [dates, setDates] = useState<DateRangeValue>({ from: null, to: null })
  const [levels, setLevels] = useState<string[]>([])
  const [actions, setActions] = useState<string[]>([])
  const [person, setPerson] = useState('')  // applied on Enter or leaving the field: the list remounts per filter
  const [draft, setDraft] = useState('')
  const [opened, setOpened] = useState<SecurityLogRow | null>(null)
  const filters: Filter[] = []
  if (dates.from) filters.push({ field: 'at', op: 'between', value: [dates.from, `${dates.to ?? dates.from}T23:59:59`] })
  if (levels.length) filters.push({ field: 'level', op: 'in', value: levels })
  if (actions.length) filters.push({ field: 'action', op: 'in', value: actions })
  if (person.trim()) filters.push({ field: 'user_name', op: 'contains', value: person.trim() })
  const toolbar = (
    <>
      <DateRangeField value={dates} onChange={setDates} label="When" />
      <FacetFilter title="Level" options={LEVELS} selected={levels} onChange={setLevels} />
      <FacetFilter title="What" options={ACTIONS} selected={actions} onChange={setActions} />
      <Input aria-label="Person" placeholder="Person, then Enter" value={draft} className="h-8 w-44"
        onChange={(e) => setDraft(e.target.value)} onBlur={() => setPerson(draft)}
        onKeyDown={(e) => { if (e.key === 'Enter') setPerson(draft) }} />
    </>
  )
  const r = opened
  return (
    <>
      <ListPage<SecurityLogRow> key={JSON.stringify(filters)} resource={resource} title="Security" columns={securityColumns}
        fixed={filters.length ? filters : undefined} toolbar={() => toolbar} onRowClick={setOpened} emptyTitle="Nothing recorded yet" />
      <Sheet open={r !== null} onOpenChange={(o) => { if (!o) setOpened(null) }} title={r ? ACTION_LABEL[r.action] ?? r.action : ''}
        description={r?.text}>
        {r && (
          <DetailList items={[
            ['Time', formatDateTime(r.at)], ['Level', r.level === 'WARNING' ? 'Warning' : 'Information'],
            ['Person', r.user_name ?? '—'], ['Role', r.role ?? '—'], ['Permission', r.permission ?? '—'],
            ['Route', r.route ?? '—'], ['IP', r.client_ip ?? '—'], ['Correlation id', r.correlation_id ?? '—'],
            ...Object.entries(r.detail ?? {}).filter(([k]) => k !== 'summary').map(([k, v]): [string, string] => [label(k), shown(v)]),
          ]} />
        )}
      </Sheet>
    </>
  )
}

/** Audit log (audit-log note §3.4, as in ABP Pro): the **Changes** tab — who changed which record, when, why, the
 *  record linked while the reader may open it — and the **Requests** tab. The app says which tabs this person has
 *  (`changes`: `audit.read`, `requests`: `audit.requests.read`, `security`: `audit.security.read`); the server still
 *  checks each read. Never exported. */
export function AuditLogPage({ client, changes = true, requests = true, security = false }: {
  client: AuditLogClient; changes?: boolean; requests?: boolean; security?: boolean
}) {
  const items = [
    ...(changes ? [{ value: 'changes', label: 'Changes', content: <AuditChangesList resource={client.changes} load={client.change} /> }] : []),
    ...(requests ? [{ value: 'requests', label: 'Requests', content: <RequestsList client={client} /> }] : []),
    ...(security ? [{ value: 'security', label: 'Security', content: <SecurityList resource={client.security} /> }] : []),
  ]
  if (items.length === 1) return items[0].content
  if (items.length === 0) return <Text tone="soft">You may not see the audit log.</Text>
  return <Tabs ariaLabel="Audit log" defaultValue={items[0].value} items={items} />
}
