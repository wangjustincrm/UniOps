import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, CircleSlash, XCircle } from 'lucide-react'
import { z } from 'zod'
import { ActionButton } from '../patterns/ActionButton'
import { CrudPage } from '../patterns/CrudPage'
import { FormDialog } from '../patterns/FormDialog'
import { SchemaForm, type FieldSpec } from '../patterns/SchemaForm'
import { useCan } from '../patterns/permissions'
import type { RecordTab } from '../patterns/RecordSheet'
import { BooleanCell } from '../primitives/cells'
import type { ColumnDef } from '../primitives/DataTable'
import { DetailList, type DetailItem } from '../primitives/DetailList'
import { formatDateTime } from '../primitives/format'
import { Icon } from '../primitives/Icon'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { StatusBadge } from '../primitives/StatusBadge'
import { Text } from '../primitives/Text'
import {
  CONNECTIONS_MANAGE, CONNECTIONS_RUN, type Connection, type ConnectionRun, type ConnectionsClient, type ConnectionTest,
  type ConnectionWrite, type TestStep,
} from './client'
import { Mark } from '../primitives/Mark'
import { mark } from '../primitives/markDef'

export const RUN_STATUS = {
  RUNNING: { label: 'Running', variant: 'info' }, SUCCEEDED: { label: 'Succeeded', variant: 'success' },
  PARTIAL: { label: 'Partly failed', variant: 'warning' }, FAILED: { label: 'Failed', variant: 'danger' },
} as const

const ERRORS: Record<string, string> = {
  'connection.name_taken': 'A connection with this name already exists.',
  'connection.write_reason': 'Say why writing is turned on (a few words).',
  'connection.latched': 'The last login was refused: clear the login latch first.',
  'connection.inactive': 'Activate the connection before running it.',
  'run.already_running': 'It is running now: wait for it to finish.',
  'connections.runs_reason': 'Say why automatic runs are turned on (a few words).',
  'entity.stale': 'This connection was changed meanwhile: close this and try again.',
}

/** The secret's field help: the rule the server applies (uniops_base/connections/kinds.py: secret_name_help). */
export const secretNameHelp = (prefix: string) =>
  `The name of a server variable that starts with ${prefix}_SECRET_CONN_ (capitals, digits and _). Only a name: the password itself is set on the server, never here.`

const optional = (max: number) => z.string().trim().max(max).nullish()
const count = (min: number, max: number) => z.preprocess((v) => (v === '' || v === null || v === undefined ? null : Number(v)),
  z.number({ message: 'Enter a whole number' }).int('Enter a whole number').min(min, `At least ${min}`).max(max, `At most ${max}`).nullable())
const hhmm = z.string().trim().regex(/^([01]\d|2[0-3]):[0-5]\d$/, 'A time such as 06:00').or(z.literal('')).nullish()
const schema = z.object({
  name: z.string().trim().min(1, 'Required').max(80),
  kind: z.string().min(1).optional(),
  host: z.string().trim().min(1, 'Required').max(255),
  port: count(1, 65535).optional(),
  username: z.string().trim().min(1, 'Required').max(120),
  secret_name: z.string().trim().min(1, 'Required').max(120),
  host_key: optional(4000),
  can_read: z.boolean().optional(),
  inbound_folder: optional(255),
  after_read: z.enum(['leave', 'move']).optional(),
  processed_folder: optional(255),
  error_folder: optional(255),
  can_write: z.boolean().optional(),
  outbound_folder: optional(255),
  reason: optional(300),
  stable_seconds: count(0, 86400).optional(),
  schedule_minutes: count(1, 1440).optional(),
  schedule_paused: z.boolean().optional(),
  active_days: z.array(z.string()).optional(),
  active_from: hhmm,
  active_to: hhmm,
}).refine((v) => !v.active_from === !v.active_to, { message: 'Give both the start and the end, or neither', path: ['active_to'] })

function fieldsFor(prefix: string, kinds: { value: string; label: string }[], row?: Connection): FieldSpec[] {
  return [
    { name: 'name', label: 'Name', required: true, section: 'Connection' },
    { name: 'kind', label: 'Kind', type: 'select', options: kinds, required: true, section: 'Connection', readOnly: !!row },
    { name: 'host', label: 'Host', required: true, section: 'Connection',
      hint: 'Only a host this server allows is ever contacted (its own list, not set here): the Test says so.' },
    { name: 'port', label: 'Port', type: 'number', section: 'Connection', hint: 'Empty: 22.' },
    { name: 'username', label: 'User name', required: true, section: 'Connection' },
    { name: 'secret_name', label: 'Secret name', required: true, section: 'Connection', hint: secretNameHelp(prefix) },
    { name: 'host_key', label: 'Pinned host key', type: 'textarea', section: 'Connection', advanced: true,
      hint: 'Pinned with the Test’s “Pin this key” after comparing its fingerprint with the partner’s. Paste one only if the partner gave it to you.' },
    { name: 'can_read', label: 'Read files', type: 'checkbox', section: 'Files' },
    { name: 'inbound_folder', label: 'Read folder', section: 'Files', showWhen: (v) => v.can_read !== false },
    { name: 'after_read', label: 'After reading', type: 'select', section: 'Files', showWhen: (v) => v.can_read !== false,
      options: [{ value: 'leave', label: 'Leave the file' }, { value: 'move', label: 'Move it to the archive folder' }] },
    { name: 'processed_folder', label: 'Archive folder', section: 'Files', showWhen: (v) => v.can_read !== false && v.after_read === 'move' },
    { name: 'error_folder', label: 'Error folder', section: 'Files', showWhen: (v) => v.can_read !== false, advanced: true },
    { name: 'stable_seconds', label: 'Unchanged for (seconds)', type: 'number', section: 'Files', advanced: true,
      hint: 'A file is read only once it has not changed for this long.' },
    { name: 'can_write', label: 'Write files', type: 'checkbox', section: 'Files',
      hint: 'Off until the partner is ready. Even on, this server writes only to hosts it allows for writing.' },
    { name: 'outbound_folder', label: 'Write folder', section: 'Files', showWhen: (v) => v.can_write === true },
    { name: 'reason', label: 'Why writing is turned on', type: 'textarea', section: 'Files', required: true,
      showWhen: (v) => v.can_write === true && !row?.can_write, hint: 'Kept with the change in its history.' },
    { name: 'schedule_minutes', label: 'Every (minutes)', type: 'number', section: 'Schedule' },
    { name: 'schedule_paused', label: 'Paused', type: 'checkbox', section: 'Schedule', hint: 'Paused: no automatic runs; Run now still runs it.' },
    { name: 'active_days', label: 'On these days', type: 'days', section: 'Schedule', hint: 'None chosen: every day.' },
    { name: 'active_from', label: 'From', section: 'Schedule', placeholder: 'HH:MM', hint: 'Toronto time. Empty, with To empty: all day.' },
    { name: 'active_to', label: 'To', section: 'Schedule', placeholder: 'HH:MM', hint: 'Before From: the window crosses midnight.' },
  ]
}

const hm = (t: string | null) => (t ? t.slice(0, 5) : '')
const toForm = (r: Connection): Record<string, unknown> => ({
  ...r, port: r.port ?? '', host_key: r.host_key ?? '', inbound_folder: r.inbound_folder ?? '', outbound_folder: r.outbound_folder ?? '',
  processed_folder: r.processed_folder ?? '', error_folder: r.error_folder ?? '', active_from: hm(r.active_from), active_to: hm(r.active_to),
  active_days: r.active_days ? r.active_days.split(',') : [], reason: '',
})
const empty = {
  name: '', kind: 'SFTP', host: '', port: '', username: '', secret_name: '', host_key: '', can_read: true, inbound_folder: '',
  after_read: 'leave', processed_folder: '', error_folder: '', can_write: false, outbound_folder: '', reason: '', stable_seconds: 0,
  schedule_minutes: '', schedule_paused: true, active_days: [], active_from: '', active_to: '',
}

function LastRun({ c }: { c: Connection }) {
  if (!c.last_run_status) return <Text tone="muted">Never</Text>
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <StatusBadge status={c.last_run_status} map={RUN_STATUS} />
      {c.last_run_at && <Text tone="muted">{formatDateTime(c.last_run_at)}</Text>}
    </span>
  )
}

const LOGIN_REFUSED = mark('Login refused', { field: 'auth_failed_at', op: 'not_null', value: null })
const columns: ColumnDef<Connection, unknown>[] = [
  { accessorKey: 'name', header: 'Name', meta: { marks: [LOGIN_REFUSED] }, cell: ({ row: { original: c } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Text wrap="words">{c.name}</Text>
      {c.auth_failed_at && <Mark of={LOGIN_REFUSED} tone="danger">Login refused</Mark>}
      {c.overdue && <Mark of={null} title="Not run within its schedule: worked out when read">Overdue</Mark>}
    </span>) },
  { accessorKey: 'kind', header: 'Kind', cell: ({ row }) => row.original.kind_label },
  { accessorKey: 'host', header: 'Host', cell: ({ row }) => row.original.host ?? '—' },
  { id: 'schedule_text', header: 'Schedule', enableSorting: false, cell: ({ row }) => <Text wrap="words">{row.original.schedule_text}</Text> },
  // The run's time and result: one column searching both (its status is a value of last_run_status).
  { id: 'last_run', header: 'Last run', meta: { fields: ['last_run_at', 'last_run_status'], sortBy: 'last_run_at' }, cell: ({ row }) => <LastRun c={row.original} /> },
  { accessorKey: 'next_run_at', header: 'Next run', cell: ({ row }) => (row.original.next_run_at ? formatDateTime(row.original.next_run_at) : '—') },
  { accessorKey: 'active', header: 'Active', cell: ({ row }) => <BooleanCell value={row.original.active} /> },
]

const STEP_ICON = { ok: CheckCircle2, failed: XCircle, not_tried: CircleSlash } as const
const STEP_TONE = { ok: 'success', failed: 'dangerStrong', not_tried: 'muted' } as const

function Steps({ steps }: { steps: TestStep[] }) {
  return (
    <ol className="flex flex-col gap-2" aria-label="Test steps">
      {steps.map((s, i) => (
        <li key={`${s.key}-${i}`} className="flex items-start gap-2">
          <Text tone={STEP_TONE[s.state]} aria-hidden><Icon icon={STEP_ICON[s.state]} /></Text>
          <span className="flex min-w-0 flex-col">
            <Text weight="medium">{s.label}<span className="sr-only">: {s.state === 'ok' ? 'passed' : s.state === 'failed' ? 'failed' : 'not tried'}</span></Text>
            {s.text && <Text size="sm" tone={s.state === 'failed' ? 'dangerStrong' : 'muted'} wrap="words">{s.text}</Text>}
          </span>
        </li>
      ))}
    </ol>
  )
}

/** The Test (connections.run): reads only, each step in plain words; an unpinned key's fingerprint with "Pin this key"
 *  (connections.manage). Nothing here ever shows a secret's value: the server never sends one. */
export function ConnectionTestPanel({ client, row }: { client: ConnectionsClient; row: Connection }) {
  const [result, setResult] = useState<ConnectionTest | null>(null)
  const seen = result?.host_key
  return (
    <Stack gap={4}>
      <Text as="p" size="sm" tone="muted">
        The Test only reads: it checks the secret is set on this server, the host is allowed, the server’s host key, the login and the folders, and stops at the first that fails.
      </Text>
      <Cluster gap={2}>
        <ActionButton permission={CONNECTIONS_RUN} whenDenied="disable" pendingLabel="Testing…" refreshes={false}
          onAction={async () => { setResult(await client.test(row.id)) }} errorMessages={ERRORS}>Test</ActionButton>
        {seen && !seen.pinned && (
          <ActionButton permission={CONNECTIONS_MANAGE} variant="secondary" pendingLabel="Pinning…" done="Host key pinned" errorMessages={ERRORS}
            onAction={async () => { await client.pinHostKey(row.id, seen.fingerprint, row.version); setResult(null) }}>
            Pin this key
          </ActionButton>
        )}
      </Cluster>
      {result && (
        <Stack gap={2} aria-live="polite">
          <Text weight="medium">{result.ok ? 'Everything worked.' : 'The Test stopped.'}</Text>
          <Steps steps={result.steps} />
          {seen && !seen.pinned && <Text size="sm">Fingerprint: <code className="break-all">{seen.fingerprint}</code>. Compare it with the one the partner gives you before pinning it.</Text>}
          {result.latched && <Text size="sm" tone="dangerStrong">The login was refused, so the connection is latched: no login is tried again until a manager clears the latch.</Text>}
        </Stack>
      )}
    </Stack>
  )
}

/** A connection's runs, newest first (connections.read). */
export function ConnectionRunsTable({ client, id }: { client: ConnectionsClient; id: number }) {
  const runs = useQuery({ queryKey: ['connections', id, 'runs'], queryFn: () => client.runs(id) })
  const cols: ColumnDef<ConnectionRun, unknown>[] = [
    { accessorKey: 'started_at', header: 'Started', cell: ({ row }) => formatDateTime(row.original.started_at) },
    { accessorKey: 'trigger', header: 'How', cell: ({ row }) => (row.original.trigger === 'MANUAL' ? 'Run now' : 'Scheduled') },
    { accessorKey: 'status', header: 'Result', cell: ({ row }) => <StatusBadge status={row.original.status} map={RUN_STATUS} /> },
    { id: 'what', header: 'What happened', enableSorting: false, cell: ({ row: { original: r } }) => (
      <Text wrap="words">{r.error ?? (typeof r.summary?.text === 'string' ? r.summary.text : '—')}</Text>) },
  ]
  return <LocalTable columns={cols} rows={runs.data ?? []} rowKey={(r) => String(r.id)} ariaLabel="Runs" fetching={runs.isFetching}
    emptyTitle={runs.isPending ? 'Loading…' : 'No runs yet'} />
}

/** Every connection's automatic runs: paused, or on (turning them on says why; audited). */
export function AutomaticRunsSwitch({ client }: { client: ConnectionsClient }) {
  const state = useQuery({ queryKey: ['connections', 'automatic-runs'], queryFn: client.automaticRuns })
  const [asking, setAsking] = useState(false)
  const canManage = useCan(CONNECTIONS_MANAGE)
  if (!state.data) return null
  const paused = state.data.paused
  return (
    <Cluster gap={2}>
      <Text>Automatic runs: <Text as="span" weight="medium">{paused ? 'paused for every connection' : 'on'}</Text></Text>
      {canManage && (paused
        ? <ActionButton size="sm" variant="secondary" onAction={() => setAsking(true)} refreshes={false}>Turn on…</ActionButton>
        : <ActionButton size="sm" variant="secondary" permission={CONNECTIONS_MANAGE} done="Automatic runs paused"
            onAction={() => client.setAutomaticRuns(true)}>Pause all</ActionButton>)}
      {asking && (
        <FormDialog open onOpenChange={(o) => { if (!o) setAsking(false) }} title="Turn automatic runs on">
          <SchemaForm schema={z.object({ reason: z.string().trim().min(3, 'Say why (a few words)').max(300) }) as never}
            fields={[{ name: 'reason', label: 'Why', type: 'textarea', required: true, hint: 'Kept in the audit log.' }]}
            defaultValues={{ reason: '' }} submitLabel="Turn on" errorMessages={ERRORS} done="Automatic runs on"
            onSubmit={async (v) => { await client.setAutomaticRuns(false, String(v.reason)) }} onCancel={() => setAsking(false)} after={() => setAsking(false)} />
        </FormDialog>
      )}
    </Cluster>
  )
}

function facts(c: Connection): DetailItem[] {
  return [
    ['Secret', `${c.secret_name ?? '—'} · ${c.secret_present ? 'set on this server' : 'not set on this server'}`],
    ['Schedule', c.schedule_text],
    ['Last run', c.last_run_status ? `${RUN_STATUS[c.last_run_status].label}${c.last_run_at ? `, ${formatDateTime(c.last_run_at)}` : ''}${c.last_run_summary ? `: ${c.last_run_summary}` : ''}` : 'Never'],
    ['Next run', c.next_run_at ? formatDateTime(c.next_run_at) : '—'],
    ...(c.auth_failed_at ? [['Login refused', `${formatDateTime(c.auth_failed_at)}${c.auth_failed_reason ? `: ${c.auth_failed_reason}` : ''}`] satisfies DetailItem] : []),
  ]
}

export interface ConnectionsPageProps {
  client: ConnectionsClient
  /** The module's prefix: its secret names start with `<prefix>_SECRET_CONN_` (the field's help says so). */
  prefix: string
  /** The kinds this module has (the server's meta lists them too). */
  kinds?: { value: string; label: string }[]
}

/** Connections (docs/design/connections.md §7): the list (Needs attention, Login refused, Inactive), the record with its
 *  settings, Test, Run now and runs; Clear login latch in its ⋯. connections.read to see, connections.run to Test and
 *  Run now, connections.manage to change. */
export function ConnectionsPage({ client, prefix, kinds = [{ value: 'SFTP', label: 'SFTP server' }] }: ConnectionsPageProps) {
  const [latched, setLatched] = useState<Connection | null>(null)
  return (
    <>
      <CrudPage<Connection, ConnectionWrite, ConnectionWrite>
        title="Connections" singular="connection" client={client.resource} columns={columns}
        writePermission={CONNECTIONS_MANAGE} createSchema={schema as never} updateSchema={schema as never}
        fields={fieldsFor(prefix, kinds)} editFields={(r) => fieldsFor(prefix, kinds, r)} immutableOnEdit={['kind']}
        emptyValues={empty} toFormValues={toForm} errorMessages={ERRORS}
        fieldLabels={{ inbound_folder: 'Read folder', outbound_folder: 'Write folder', processed_folder: 'Archive folder', secret_name: 'Secret name' }}
        notice={<AutomaticRunsSwitch client={client} />}
        recordTitle={(r) => r.name} recordSubtitle={(r) => `${r.kind_label} · ${r.host ?? ''}`}
        recordActions={(r) => (
          <ActionButton permission={CONNECTIONS_RUN} size="sm" variant="secondary" pendingLabel="Starting…" done="Run started"
            errorMessages={ERRORS} disabled={!r.active || !!r.auth_failed_at}
            disabledReason={!r.active ? 'Activate the connection first.' : 'The last login was refused: clear the login latch first.'}
            onAction={() => client.runNow(r.id)}>Run now</ActionButton>
        )}
        detailTabs={(r, details): RecordTab[] => [
          { ...details, render: () => <Stack gap={4}><DetailList items={facts(r)} />{details.render()}</Stack> },
          { id: 'test', label: 'Test', render: () => <ConnectionTestPanel client={client} row={r} /> },
          { id: 'runs', label: 'Runs', render: () => <ConnectionRunsTable client={client} id={r.id} /> },
        ]}
        recordMore={(r) => (r.auth_failed_at ? [{ label: 'Clear login latch…', permission: CONNECTIONS_MANAGE, opensDialog: true,
          hint: 'Lets runs and Tests log in again', onSelect: () => setLatched(r) }] : [])}
      />
      {latched && (
        <FormDialog open onOpenChange={(o) => { if (!o) setLatched(null) }} title={`Clear the login latch: ${latched.name}`}
          description="Check the user name and the password set on the server first: another refused login latches it again, and a partner may lock the account after a few.">
          <SchemaForm schema={z.object({}) as never} fields={[]} defaultValues={{}} submitLabel="Clear the latch" errorMessages={ERRORS}
            done="Login latch cleared" onSubmit={async () => { await client.clearLatch(latched.id, latched.version) }}
            onCancel={() => setLatched(null)} after={() => setLatched(null)} />
        </FormDialog>
      )}
    </>
  )
}
