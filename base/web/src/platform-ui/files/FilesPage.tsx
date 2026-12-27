import { DownloadButton } from '../patterns/DownloadButton'
import { ListPage } from '../patterns/ListPage'
import { historyValues, RecordHistory } from '../patterns/RecordHistory'
import { RecordSheet } from '../patterns/RecordSheet'
import { defineActions } from '../patterns/recordActions'
import { useRecordActionItems } from '../patterns/recordActionItems'
import { RefLink } from '../patterns/RefLink'
import { useCan } from '../patterns/permissions'
import type { HealthCheckLink } from '../patterns/HealthPage'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { DetailList, type DetailItem } from '../primitives/DetailList'
import { formatDateTime } from '../primitives/format'
import { StatusBadge } from '../primitives/StatusBadge'
import { Text } from '../primitives/Text'
import type { Filter } from '../resource/querySpec'
import { RUN_STATUS } from '../connections/ConnectionsPage'
import {
  FILES_CONTENT_READ, FILES_RETRY, RUN_RECORD_TYPE, RUNS_READ, type FileRecord, type FilesClient, type FileStatus, type JobRun, type RunLogLevel,
  type RunLogLine,
} from './client'
import { Mark } from '../primitives/Mark'
import { mark } from '../primitives/markDef'

/** A file's status in words: a received file's, then a sent file's. */
export const FILE_STATUS: Record<FileStatus, { label: string; variant: 'info' | 'success' | 'warning' | 'danger' | 'neutral' }> = {
  PENDING: { label: 'Waiting', variant: 'info' }, PROCESSING: { label: 'Being read', variant: 'info' },
  PROCESSED: { label: 'Read', variant: 'success' }, FAILED: { label: 'Failed', variant: 'danger' },
  SKIPPED: { label: 'Skipped', variant: 'neutral' }, DUPLICATE: { label: 'Duplicate', variant: 'neutral' },
  READY: { label: 'Ready to send', variant: 'info' }, SENDING: { label: 'Sending', variant: 'info' },
  SENT: { label: 'Sent', variant: 'success' }, SUPPRESSED: { label: 'Not sent (writing is off)', variant: 'warning' },
  REPLACED: { label: 'Replaced', variant: 'neutral' }, CANCELLED: { label: 'Cancelled', variant: 'neutral' },
}
const LEVEL: Record<RunLogLevel, { label: string; variant: 'info' | 'warning' | 'danger' | 'neutral' }> = {
  DEBUG: { label: 'Debug', variant: 'neutral' }, INFO: { label: 'Info', variant: 'info' },
  WARNING: { label: 'Warning', variant: 'warning' }, ERROR: { label: 'Error', variant: 'danger' },
}
const ERRORS: Record<string, string> = {
  'file.not_stuck': 'Only a received file nobody could read.',
  'file.no_content': 'It was never downloaded: there is nothing to read again.',
}

const bytes = (n: number | null) => (n == null ? '—' : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`)
const stuck = (f: FileRecord) => f.direction === 'IN' && (f.status === 'FAILED' || (f.status === 'PENDING' && f.kind === 'UNKNOWN'))
const notStuck = (f: FileRecord) => (stuck(f) ? true as const : `Only a received file nobody could read (it is ${FILE_STATUS[f.status]?.label ?? f.status}).`)

/** Read again, Ignore (files.retry): the server's actions (uniops_base/file_register/service.py), one file at a time. */
export const FILE_ACTIONS = defineActions<FileRecord>([{
  id: 'read_again', label: 'Read again', permission: FILES_RETRY, scope: 'single', placement: ['row', 'header'], primary: 1,
  eligible: (f) => { const s = notStuck(f); return s !== true ? s : f.has_content ? true : 'It was never downloaded: there is nothing to read again.' },
  description: 'The file is read again from its stored bytes; nothing is downloaded or sent.',
  will: (n) => `${n} will be read again`, done: (n) => `${n} read again`,
}, {
  id: 'ignore', label: 'Ignore', permission: FILES_RETRY, scope: 'single', placement: ['row', 'header'], primary: 2,
  eligible: notStuck, input: { reason: { label: 'Why it can be ignored' } },
  description: 'The file is marked Skipped with your reason; its task closes. Nothing is sent.',
  will: (n) => `${n} will be ignored`, done: (n) => `${n} ignored`,
}])

/** The records a file belongs to, each a link for whom may open it (else its name only), or why it has none. */
export function FileLinks({ file, max = 50 }: { file: Pick<FileRecord, 'links' | 'links_total' | 'no_link_reason'>; max?: number }) {
  if (!file.links.length) return <Text tone="muted" wrap="words">{file.no_link_reason ?? 'It belongs to no record'}</Text>
  const shown = file.links.slice(0, max)
  const more = file.links_total - shown.length
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
      {shown.map((l) => (
        <Text key={`${l.type}:${l.key}`} size="sm">
          {l.open ? <RefLink record={{ type: l.type, key: l.key }} readable>{l.title}</RefLink> : (
            // said in the text, not only on hover (touch and keyboard never see a title): "Contact #3 (no access)"
            <span title={`${l.type_label}: you may not open it`}>{l.type_label} {l.title} <Text tone="muted">(no access)</Text></span>
          )}
        </Text>
      ))}
      {more > 0 && <Text tone="muted" size="sm">and {more} more</Text>}
    </span>
  )
}

/** Health's Files check (file-register.md §7), dealt with on the Files page (`page`, its list `resource`): one link for
 *  each thing it counts. The third has no preset and no time cut (the check counts PENDING past its minutes): it opens
 *  every received file still waiting, oldest first, so it names them as waiting, not as stuck. */
export const filesHealthLinks = (page = '/files', resource = 'files'): HealthCheckLink[] => [
  { to: page, label: 'Received, failed', view: { resource, view: 'received_failed' } },
  { to: page, label: 'Sent, not delivered', view: { resource, view: 'not_delivered' } },
  { to: page, label: 'Received, still waiting', view: { resource, view: { name: 'Received, still waiting', state: {
    filters: [{ field: 'direction', op: 'eq', value: 'IN' }, { field: 'status', op: 'eq', value: 'PENDING' }],
    sort: [{ field: 'created_at' }] } } } },
]

const f = columnsOf<FileRecord>()
const RECEIVED = mark('Received', { field: 'direction', op: 'eq', value: 'IN' })
const SENT = mark('Sent', { field: 'direction', op: 'eq', value: 'OUT' })
/** Belongs to says nothing a row's Why already says: a skipped or duplicate file (nothing stored) shows "—" there. */
export const linksRepeatWhy = (r: Pick<FileRecord, 'links' | 'error' | 'no_link_reason'>) =>
  !r.links.length && !!r.error && !!r.no_link_reason?.includes(r.error)
const fileColumns: ColumnDef<FileRecord, unknown>[] = [
  { accessorKey: 'remote_name', header: 'File', cell: ({ row: { original: r } }) => <Text wrap="words">{r.remote_name ?? `File #${r.id}`}</Text> },
  // its own column (the column chooser can hide it), not a badge before every name
  { accessorKey: 'direction', header: 'Direction', meta: { marks: [RECEIVED, SENT] }, cell: ({ row: { original: r } }) => (
    <Mark of={r.direction === 'IN' ? RECEIVED : SENT}>{r.direction === 'IN' ? 'Received' : 'Sent'}</Mark>) },
  { accessorKey: 'kind', header: 'Kind', cell: ({ row }) => (row.original.kind === 'UNKNOWN' ? '—' : row.original.kind) },
  { accessorKey: 'status', header: 'Status', meta: { card: 'badge' }, cell: ({ row }) => <StatusBadge status={row.original.status} map={FILE_STATUS} /> },
  { id: 'links', header: 'Belongs to', enableSorting: false, cell: ({ row }) => (linksRepeatWhy(row.original) ? '—' : <FileLinks file={row.original} max={3} />) },
  { accessorKey: 'size', header: 'Size', cell: ({ row }) => bytes(row.original.size) },
  f.datetime('created_at', 'Received or made'),
  { accessorKey: 'error', header: 'Why', enableSorting: false, cell: ({ row }) => <Text wrap="clamp2">{row.original.error ?? '—'}</Text> },
]

/** A log line's run: a link to it for whom may read the runs (where the app has a page for runs), named by its job and
 *  start where the server says them (UX 9), else its number. */
function RunRef({ id, job, at }: { id: number; job?: string | null; at?: string | null }) {
  return <RefLink record={{ type: RUN_RECORD_TYPE, key: id }} readable={useCan(RUNS_READ)}>{job ? `${job} · ${formatDateTime(at)}` : `#${id}`}</RefLink>
}

const l = columnsOf<RunLogLine>()
const logColumns: ColumnDef<RunLogLine, unknown>[] = [
  l.datetime('at', 'When'),
  { accessorKey: 'level', header: 'Level', meta: { card: 'badge' }, cell: ({ row }) => <StatusBadge status={row.original.level} map={LEVEL} /> },
  { accessorKey: 'message', header: 'What happened', enableSorting: false, cell: ({ row }) => <Text wrap="words">{row.original.message}</Text> },
  { accessorKey: 'run_id', header: 'Run', meta: { ref: false }, cell: ({ row: { original: r } }) => (r.run_id == null ? '—' : <RunRef id={r.run_id} job={r.run_job} at={r.run_started_at} />) },
  // the file: a link by the list's /meta (`ref`, readable for this person), else this text; its name where the server
  // gives it (only to whom may open it), else its number
  { accessorKey: 'file_id', header: 'File', cell: ({ row: { original: r } }) => (r.file_id == null ? '—' : r.file_title ?? `#${r.file_id}`) },
]

/** The run log (runs.read): words only, newest first; inside a run's or a file's record, only its own lines
 *  (`fixed`). Append-only: nothing here changes it. */
export function RunLogTable({ client, fixed, title }: { client: FilesClient; fixed?: Filter[]; title?: string }) {
  return <ListPage<RunLogLine> resource={client.log} title={title} columns={logColumns} fixed={fixed}
    takesOpenRequests={false} emptyTitle="Nothing written yet" emptyText="Each run writes here what it did, in words." />
}

function FileSheet({ file, client, runsReadable }: { file: FileRecord; client: FilesClient; runsReadable: boolean }) {
  const { items, dialog } = useRecordActionItems(file, FILE_ACTIONS)
  const facts: DetailItem[] = [
    ['Direction', file.direction === 'IN' ? 'Received' : 'Sent'], ['Kind', file.kind === 'UNKNOWN' ? 'Not known' : file.kind],
    ['Status', FILE_STATUS[file.status]?.label ?? file.status], ['Why', file.error], ['Size', bytes(file.size)],
    ['SHA-256', file.sha256 ? <code key="h" className="break-all text-xs">{file.sha256}</code> : null],
    ['Received or made', formatDateTime(file.created_at)], ['Modified on the server', file.remote_mtime && formatDateTime(file.remote_mtime)],
    ...(file.direction === 'OUT' ? [['Sent', file.sent_at && formatDateTime(file.sent_at)] satisfies DetailItem] : []),
    ['Original kept', file.has_content ? 'Yes' : 'No: a duplicate, too large or not ours keeps no bytes'],
  ]
  return (
    <>
      <RecordSheet title={file.remote_name ?? `File #${file.id}`} subtitle={`${file.direction === 'IN' ? 'Received' : 'Sent'} file #${file.id}`}
        badges={<StatusBadge status={file.status} map={FILE_STATUS} />} bar={items} errorMessages={ERRORS}
        actions={file.has_content ? (
          <DownloadButton permission={FILES_CONTENT_READ} whenDenied="hide" onAction={() => client.downloadOriginal(file)}
            pendingLabel="Downloading…">Download the original</DownloadButton>) : undefined}
        tabs={[
          { id: 'file', label: 'File', render: () => <DetailList items={facts} /> },
          { id: 'links', label: 'Belongs to', count: file.links_total, render: () => <FileLinks file={file} /> },
          ...(runsReadable ? [{ id: 'log', label: 'Log', render: () => <RunLogTable client={client} fixed={[{ field: 'file_id', op: 'eq', value: String(file.id), label: `File #${file.id}` }]} /> }] : []),
          { id: 'history', label: 'History', render: () => <RecordHistory resource={client.files} id={file.id} values={historyValues({ maps: { status: FILE_STATUS } })} /> },
        ]} />
      {dialog}
    </>
  )
}

export interface FilesPageProps {
  client: FilesClient
  /** The person holds runs.read: a file's Log tab (the app knows its permissions; the server checks each read). */
  runsReadable?: boolean
}

/** Files (docs/design/file-register.md §5): every file received or sent, where from, what became of it and the records
 *  it belongs to; a file's record with its log, history and the original (files.content.read, each download in the
 *  audit log, always an attachment). Read again and Ignore (files.retry) on a received file nobody could read. */
export function FilesPage({ client, runsReadable = false }: FilesPageProps) {
  return (
    <ListPage<FileRecord> resource={client.files} title="Files" columns={fileColumns} actions={FILE_ACTIONS} errorMessages={ERRORS}
      recordName={(r) => r.remote_name ?? `File #${r.id}`}
      emptyTitle="No files yet" emptyText="A connection's run puts here each file it reads; a module puts here each file it sends."
      renderDetail={(r) => <FileSheet file={r} client={client} runsReadable={runsReadable} />} />
  )
}

const runColumns: ColumnDef<JobRun, unknown>[] = [
  columnsOf<JobRun>().datetime('started_at', 'Started'),
  { accessorKey: 'job', header: 'Job', cell: ({ row }) => <Text wrap="words">{row.original.job}{runFor(row.original) ? ` · ${runFor(row.original)}` : ''}</Text> },
  { accessorKey: 'trigger', header: 'How', cell: ({ row }) => (row.original.trigger === 'MANUAL' ? 'Run now' : 'Scheduled') },
  { accessorKey: 'status', header: 'Result', meta: { card: 'badge' }, cell: ({ row }) => <StatusBadge status={row.original.status} map={RUN_STATUS} /> },
  { id: 'what', header: 'What happened', enableSorting: false, cell: ({ row }) => <Text wrap="clamp2">{runWords(row.original)}</Text> },
]

/** What a run was for: the connection's name where the server gives it, else the scope as stored. */
const runFor = (r: Pick<JobRun, 'scope' | 'scope_label'>) => r.scope_label ?? r.scope

/** A run in words: its error, else its summary's text. */
export const runWords = (r: Pick<JobRun, 'error' | 'summary'>) => r.error ?? (typeof r.summary?.text === 'string' ? r.summary.text : '—')

function RunSheet({ run, client }: { run: JobRun; client: FilesClient }) {
  const facts: DetailItem[] = [
    ['Job', run.job], ['For', runFor(run)], ['How', run.trigger === 'MANUAL' ? 'Run now' : 'Scheduled'],
    ['Started', formatDateTime(run.started_at)], ['Finished', run.finished_at ? formatDateTime(run.finished_at) : 'Still running'],
    ['Last heartbeat', formatDateTime(run.heartbeat_at)], ['What happened', runWords(run)],
  ]
  return (
    <RecordSheet title={`Run #${run.id}`} copyTitle={false} subtitle={run.job} badges={<StatusBadge status={run.status} map={RUN_STATUS} />}
      tabs={[
        { id: 'run', label: 'Run', render: () => <DetailList items={facts} /> },
        { id: 'log', label: 'Log', render: () => <RunLogTable client={client} fixed={[{ field: 'run_id', op: 'eq', value: String(run.id), label: `Run #${run.id}` }]} /> },
      ]} />
  )
}

/** Runs (runs.read): every scheduled job's runs, newest first, followed live while one runs; a run's record shows its
 *  log. Read-only. */
export function RunsPage({ client }: { client: FilesClient }) {
  return (
    <ListPage<JobRun> resource={client.runs} title="Runs" columns={runColumns}
      emptyTitle="No runs yet" emptyText="A scheduled job, or Run now on a connection, writes a run here."
      renderDetail={(r) => <RunSheet run={r} client={client} />} />
  )
}

/** The Run log page (runs.read). */
export function RunLogPage({ client }: { client: FilesClient }) {
  return <RunLogTable client={client} title="Run log" />
}
