import { useGoTo, useOpenView } from './openRecord'
import { useLookup } from './useRecord'
import { QueryState } from './QueryState'
import { Section } from './Section'
import { Button, Badge } from '../primitives/shell'
import { Callout } from '../primitives/Callout'
import type { ColumnDef } from '../primitives/DataTable'
import { DetailList } from '../primitives/DetailList'
import { formatDateTime } from '../primitives/format'
import { Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { PageHeader } from '../primitives/PageHeader'
import { Text } from '../primitives/Text'
import type { HttpClient } from '../resource/ResourceClient'
import type { ViewRequest } from '../resource/viewRequests'

export type HealthResult = 'PASSED' | 'WARNING' | 'FAILED' | 'NOT_APPLICABLE'

/** One check (uniops_base/health.py): its result and what it found, in words. */
export interface HealthCheck {
  key: string
  label: string
  result: HealthResult
  detail: string
  count: number | null
}

/** A switch or a feature: on / off, or "set" — never its value. */
export interface HealthFact { name: string; value: string }

export interface HealthTask {
  name: string
  state: 'running' | 'finished' | 'failed' | 'cancelled'
  started_at: string
  ended_at: string | null
  /** The exception's type only: never its message. */
  error_type: string | null
}

export interface HealthRead {
  result: Exclude<HealthResult, 'NOT_APPLICABLE'>
  checked_at: string
  app: string
  checks: HealthCheck[]
  features: HealthFact[]
  switches: HealthFact[]
  /** The NAMES of the secret variables that are set. */
  secrets_set: string[]
  tasks: HealthTask[]
  log_levels: { logger: string; level: string }[]
  /** The five latest runs of the scheduled jobs (where the app has them): a failure in words, never a server's reply. */
  last_runs?: HealthLastRun[]
}

export interface HealthLastRun {
  id: number
  job: string
  scope: string | null
  trigger: 'SCHEDULE' | 'MANUAL'
  status: 'RUNNING' | 'SUCCEEDED' | 'PARTIAL' | 'FAILED'
  started_at: string
  finished_at: string | null
  error: string | null
  /** What `scope` names, in words (a connection's name), where the server knows it. */
  scope_label?: string | null
}

export interface HealthClient { read: () => Promise<HealthRead> }

/** `GET /system/health` (uniops_base.health, read with system.health.read). */
export function createHealthClient(http: HttpClient): HealthClient {
  return { read: () => http.get<HealthRead>('/system/health') }
}

const RESULT: Record<HealthResult, { label: string; variant: 'success' | 'warning' | 'danger' | 'neutral' }> = {
  PASSED: { label: 'Passed', variant: 'success' },
  WARNING: { label: 'Warning', variant: 'warning' },
  FAILED: { label: 'Failed', variant: 'danger' },
  NOT_APPLICABLE: { label: 'Not applicable', variant: 'neutral' },
}
const SUMMARY: Record<HealthRead['result'], { tone: 'info' | 'warning' | 'danger'; title: string }> = {
  PASSED: { tone: 'info', title: 'Every check passed' },
  WARNING: { tone: 'warning', title: 'Something needs a look' },
  FAILED: { tone: 'danger', title: 'Something is broken' },
}
const STATE: Record<HealthTask['state'], { label: string; variant: 'success' | 'warning' | 'neutral' | 'info' }> = {
  running: { label: 'Running', variant: 'info' }, finished: { label: 'Finished', variant: 'success' },
  failed: { label: 'Failed', variant: 'warning' }, cancelled: { label: 'Cancelled', variant: 'neutral' },
}

const RUN: Record<HealthLastRun['status'], { label: string; variant: 'success' | 'warning' | 'danger' | 'info' }> = {
  RUNNING: { label: 'Running', variant: 'info' }, SUCCEEDED: { label: 'Succeeded', variant: 'success' },
  PARTIAL: { label: 'Partly failed', variant: 'warning' }, FAILED: { label: 'Failed', variant: 'danger' },
}
const RUNS: ColumnDef<HealthLastRun, unknown>[] = [
  { id: 'started', header: 'Started', cell: ({ row }) => formatDateTime(row.original.started_at) },
  { id: 'job', header: 'Job', cell: ({ row: { original: r } }) => { const what = r.scope_label ?? r.scope; return `${r.job}${what ? ` · ${what}` : ''}` } },
  { id: 'trigger', header: 'How', cell: ({ row }) => (row.original.trigger === 'MANUAL' ? 'Run now' : 'Scheduled') },
  { id: 'status', header: 'Result', cell: ({ row }) => <Badge variant={RUN[row.original.status].variant}>{RUN[row.original.status].label}</Badge> },
  { id: 'error', header: 'Error', cell: ({ row }) => row.original.error ?? '—' },
]

const TASKS: ColumnDef<HealthTask, unknown>[] = [
  { id: 'name', header: 'Task', cell: ({ row }) => <span className="font-mono text-xs">{row.original.name}</span> },
  { id: 'state', header: 'State', cell: ({ row }) => <Badge variant={STATE[row.original.state].variant}>{STATE[row.original.state].label}</Badge> },
  { id: 'started', header: 'Started', cell: ({ row }) => formatDateTime(row.original.started_at) },
  { id: 'ended', header: 'Ended', cell: ({ row }) => (row.original.ended_at ? formatDateTime(row.original.ended_at) : '—') },
  { id: 'error', header: 'Error', cell: ({ row }) => row.original.error_type ?? '—' },
]

/** Where a check's finding is dealt with: a page, and on a list page the view to open it with (`resource`: the list's
 *  views key, e.g. "files"; `view`: a system view's key, or filters made on the spot). */
export interface HealthCheckLink { to: string; label: string; view?: { resource: string; view: ViewRequest } }
/** Per check, as the app routes it: `{ 'identity.unheld': { to: '/roles', label: 'Open Roles' } }`, or several links (a
 *  check that counts several things: one link each). Shown only while the check needs a look. */
export type HealthCheckLinks = Record<string, HealthCheckLink | HealthCheckLink[]>

function Checks({ checks, links = {} }: { checks: HealthCheck[]; links?: HealthCheckLinks }) {
  const goTo = useGoTo()
  const openView = useOpenView()
  const go = (l: HealthCheckLink) => (l.view ? openView(l.to, l.view.resource, l.view.view) : goTo(l.to))
  const linksOf = (key: string): HealthCheckLink[] => { const l = links[key]; return l ? (Array.isArray(l) ? l : [l]) : [] }
  return (
    <ul aria-label="Checks" className="flex flex-col divide-y divide-neutral-100">
      {checks.map((c) => (
        <li key={c.key} data-check={c.key} data-result={c.result} className="flex flex-col gap-1 py-2 sm:flex-row sm:items-start sm:gap-3">
          <span className="shrink-0 sm:w-32"><Badge variant={RESULT[c.result].variant}>{RESULT[c.result].label}</Badge></span>
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-medium text-neutral-800">{c.label}</span>
            <span className="block text-sm text-neutral-600 wrap-anywhere">{c.detail}</span>
            {c.result !== 'PASSED' && c.result !== 'NOT_APPLICABLE' && linksOf(c.key).length > 0 && (
              <span className="mt-1 flex flex-wrap gap-1">
                {linksOf(c.key).map((l) => <Button key={l.label} size="sm" variant="ghost" onClick={() => go(l)}>{l.label}</Button>)}
              </span>
            )}
          </span>
        </li>
      ))}
    </ul>
  )
}

const counts = (checks: HealthCheck[]) => {
  const n = (r: HealthResult) => checks.filter((c) => c.result === r).length
  const w = n('WARNING')
  return `${w} warning${w === 1 ? '' : 's'}, ${n('FAILED')} failed, ${n('NOT_APPLICABLE')} not applicable to this app`
}

const facts = (list: HealthFact[]): [string, string][] => list.map((f) => [f.name, f.value])

/** Health (phase 2 gap 11): the checks with the worst first deciding the result; the last runs of the scheduled jobs;
 *  the background tasks; what the
 *  server runs with (on / off, the names of the secrets set: never a value); each logger's level now. A check that
 *  does not apply to this app (no outbox, no scheduled jobs) says so and never counts. Read-only. */
export function HealthPage({ client, checkLinks }: { client: HealthClient; checkLinks?: HealthCheckLinks }) {
  const q = useLookup(['system', 'health'], client.read)
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Health" actions={<Button size="sm" variant="secondary" onClick={() => void q.refetch()} disabled={q.isFetching}>Check again</Button>} />
      <QueryState q={q}>
        {(h) => (
          <Stack gap={4}>
            <Callout tone={SUMMARY[h.result].tone} title={SUMMARY[h.result].title} label="Result">
              <Text size="sm">Checked {formatDateTime(h.checked_at)} — {counts(h.checks)}.</Text>
            </Callout>
            <Section title="Checks"><Checks checks={h.checks} links={checkLinks} /></Section>
            {h.last_runs !== undefined && (
              <Section title="Last runs">
                <Text size="sm" tone="muted">The five latest runs of the scheduled jobs. A failure shows in words, never what a server answered.</Text>
                <LocalTable<HealthLastRun> ariaLabel="Last runs" columns={RUNS} rows={h.last_runs} rowKey={(r) => String(r.id)} emptyTitle="No run yet" />
              </Section>
            )}
            <Section title="Background tasks">
              <Text size="sm" tone="muted">The latest task of each name in this server process. A failure shows the error's type only.</Text>
              <LocalTable<HealthTask> ariaLabel="Background tasks" columns={TASKS} rows={h.tasks} rowKey={(t) => t.name} emptyTitle="No background task started" />
            </Section>
            <Section title="What the server runs with">
              <Text size="sm" tone="muted">Switches as on or off, and the names of the secrets that are set: never a value.</Text>
              <DetailList items={[...facts(h.features), ...facts(h.switches),
                ['Secrets set', h.secrets_set.length ? h.secrets_set.join(', ') : 'none']]} />
            </Section>
            <Section title="Log levels">
              <DetailList items={h.log_levels.map((l) => [l.logger || 'Everything else (root)', l.level] as [string, string])} />
            </Section>
          </Stack>
        )}
      </QueryState>
    </div>
  )
}
