import { factTone } from '@/features/common/statusTones'
import { Landmark, Server, ShoppingBag } from 'lucide-react'
import { Mark, mark, CrudPage, DateTimeCell, Hint, StatusCell, Tooltip, formatShortMoment, type ColumnDef, Cluster, Stack, Text, Icon } from '@/platform-ui'
import { ConnectionFiles } from './ConnectionFiles'
import { NextRun, SchedulerOffBanner } from './SchedulerState'
import { ConnectionRowActions } from './ConnectionRowActions'
import { ConnectionChecklist } from './ConnectionChecklist'
import { ConnectionSchedule } from './ConnectionSchedule'
import { ConnectionSummary } from './ConnectionSummary'
import { HealthBadge } from './HealthBadge'
import { RunNowButton } from './RunNowButton'
import { connectionHealth } from './connectionHealth'
import {
  KIND_LABEL, isStore, connectionsClient, scheduleLabel,
  type ConnectionCreate, type ConnectionRead, type ConnectionUpdate,
} from './connectionsApi'
import {
  connectionCreateSchema, connectionEmptyValues, connectionFieldLabels, connectionFields, connectionSettingsFields, connectionToFormValues, connectionUpdateSchema,
} from './connectionSchema'

// Paused: a mark the list can find (Mark `of`, column meta `marks`).
const PAUSED = mark('Paused', { field: 'schedule_paused', op: 'eq', value: 'true' })

/** A folder on one line, cut with "…" when long; the whole path on hover. Off: where it would go. */
function FolderHint({ path, off = false }: { path: string; off?: boolean }) {
  return (
    <Tooltip tip={off ? `Would write to ${path} (Write is off)` : path}>
      <Text size="xs" wrap="truncate" tone={off ? 'faint' : 'soft'} className="block max-w-[11rem]">{path}</Text>
    </Tooltip>
  )
}

// Kind, Host and After read stay in the column chooser (fields of the list's /meta, hidden at first).
const columns: ColumnDef<ConnectionRead, unknown>[] = [
  { accessorKey: 'name', header: 'Connection', cell: ({ row: { original: c } }) => (
    <Cluster as="span" gap={2} align="center">
      <Tooltip tip={KIND_LABEL[c.kind]}>
        <span>{c.kind === 'SFTP' ? <Icon icon={Server} tone="primary" label="SFTP" />
          : isStore(c.kind) ? <Icon icon={ShoppingBag} tone="primary" label={KIND_LABEL[c.kind]} />
            : <Icon icon={Landmark} tone="primary" label={KIND_LABEL[c.kind]} />}</span>
      </Tooltip>
      <Stack as="span" gap={0}><Text weight="medium">{c.name}</Text>{c.host && <Hint className="break-all">{c.host}</Hint>}</Stack>
    </Cluster>
  ) },
  { id: 'health', header: 'Health', cell: ({ row }) => <HealthBadge c={row.original} /> },
  // What Sales may do on it, and where (the connection's two ticks; user 2026-11-12).
  { accessorKey: 'can_read', header: 'Read', cell: ({ row: { original: c } }) => (
    <Stack as="span" gap={0.5} align="start">
      <Mark of="column" tone={c.can_read ? 'success' : 'neutral'}>{c.can_read ? 'On' : 'Off'}</Mark>
      {c.can_read && c.kind === 'SFTP' && c.inbound_folder && <FolderHint path={c.inbound_folder} />}
    </Stack>
  ) },
  { accessorKey: 'can_write', header: 'Write', cell: ({ row: { original: c } }) => (
    <Stack as="span" gap={0.5} align="start">
      <Mark of="column" tone={c.can_write ? 'success' : 'neutral'}>{c.can_write ? 'On' : 'Off'}</Mark>
      {c.kind === 'SFTP' && c.outbound_folder && <FolderHint path={c.outbound_folder} off={!c.can_write} />}
    </Stack>
  ) },
  { id: 'schedule', header: 'Schedule', cell: ({ row: { original: c } }) => c.schedule_paused
    ? <Mark of={PAUSED} tone="warning">Paused</Mark> : scheduleLabel(c),
    meta: { fields: ['schedule_minutes', 'schedule_paused'], sortBy: 'schedule_minutes', marks: [PAUSED] } },
  // The run's time and result: one column searching both (its status is a value of last_run_status).
  { id: 'last_run', header: 'Last run', meta: { fields: ['last_run_at', 'last_run_status'], sortBy: 'last_run_at' }, cell: ({ row: { original: c } }) => !c.last_run_at ? '—' : (
    <Stack as="span" gap={0}>
      <Cluster as="span" gap={1} align="center"><DateTimeCell value={c.last_run_at} />{c.last_run_status && <StatusCell value={c.last_run_status} />}</Cluster>
      {c.last_run_summary && <Hint>{c.last_run_summary}</Hint>}
    </Stack>
  ) },
  { accessorKey: 'next_run_at', header: 'Next run', cell: ({ row }) => <NextRun c={row.original} /> },
]

const errorMessages: Record<string, string> = {
  'connection.name_taken': 'A connection with this name already exists.',
  'entity.stale': 'Someone else changed this connection. Close the form and open it again.',
  'auth.forbidden': 'You do not have permission to change connections.',
  'connection.go_live_gate': 'Writing can be turned on once every go-live notification has a recipient and was tested: Configuration → Notifications (Health lists what is missing).',
  'connection.write_reason': 'Say why writing is turned on (Why writing is turned on, under Write). A CSV file cannot turn it on: use the connection\'s page.',
  'connection.folder_is_write_folder': 'The read, archive and error folders must not be the write folder.',
}

/** Configuration → Connections (design §3.1, §5.1, §5.3). */
export default function ConnectionsPage() {
  return (
    <CrudPage<ConnectionRead, ConnectionCreate, ConnectionUpdate>
      title="Connections"
      singular="connection"
      
      client={connectionsClient}
      columns={columns}
      rowActions={(c) => <ConnectionRowActions connection={c} />}
      writePermission="sales.config"
      createSchema={connectionCreateSchema}
      updateSchema={connectionUpdateSchema}
      fields={connectionFields}
      editFields={connectionSettingsFields}
      immutableOnEdit={['name']}
      emptyValues={connectionEmptyValues}
      toFormValues={connectionToFormValues}
      csvImport
      errorMessages={errorMessages}
      fieldLabels={connectionFieldLabels}
      notice={<Stack gap={2}><ConnectionSummary /><SchedulerOffBanner /></Stack>}
      openAfterCreate="overview"
      detailSize="lg"
      recordActions={(c) => <RunNowButton connection={c} />}
      recordTitle={(c) => c.name}
      recordSubtitle={(c) => [c.kind, c.host, c.partner_code].filter(Boolean).join(' · ')}
      recordFacts={(c) => [
        { label: 'Health', value: connectionHealth(c).label, tone: connectionHealth(c).tone },
        { label: 'Read', value: c.can_read ? 'On' : 'Off', tone: c.can_read ? 'success' : 'neutral',
          hint: c.kind === 'SFTP' && c.can_read ? c.inbound_folder ?? undefined : undefined },
        { label: 'Write', value: c.can_write ? 'On' : 'Off', tone: c.can_write ? 'success' : 'neutral',
          hint: c.kind === 'SFTP' && c.can_write ? c.outbound_folder ?? undefined : undefined },
        { label: 'Schedule', value: c.schedule_paused ? 'Paused' : `Every ${c.schedule_minutes} min`, tone: c.schedule_paused ? 'warning' : 'neutral' },
        { label: 'Last run', value: c.last_run_status ?? '—', tone: factTone(c.last_run_status),
          hint: c.last_run_at ? formatShortMoment(c.last_run_at) : undefined },
        { label: 'Next run', value: <NextRun c={c} compact />, tone: c.overdue ? 'danger' : 'neutral' },
      ]}
      detailTabs={(c, details) => [
        { id: 'overview', label: 'Overview', tone: ['danger', 'warning'].includes(connectionHealth(c).tone) ? connectionHealth(c).tone as 'danger' | 'warning' : undefined,
          render: () => <ConnectionChecklist connection={c} /> },
        { ...details, label: 'Settings' },
        { id: 'schedule', label: 'Schedule', tone: c.last_run_status === 'FAILED' ? 'danger' : undefined,
          render: () => <><SchedulerOffBanner /><ConnectionSchedule connection={c} /></> },
        { id: 'files', label: 'Files', render: () => <ConnectionFiles connection={c} /> },
      ]}
    />
  )
}
