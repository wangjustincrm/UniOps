import { useCallback, useMemo, useState } from 'react'
import { Send } from 'lucide-react'
import { z } from 'zod'
import { CrudPage } from '../../patterns/CrudPage'
import { ListPage } from '../../patterns/ListPage'
import { RecordSheet } from '../../patterns/RecordSheet'
import { RefLink } from '../../patterns/RefLink'
import { RowActions } from '../../patterns/RowActions'
import type { FieldSpec } from '../../patterns/SchemaForm'
import { SensitiveValue } from '../../patterns/SensitiveValue'
import { useCan } from '../../patterns/permissions'
import { useLookup } from '../../patterns/useRecord'
import { Callout } from '../../primitives/Callout'
import { columnsOf } from '../../primitives/columns'
import type { ColumnDef } from '../../primitives/DataTable'
import { DetailList, type DetailItem } from '../../primitives/DetailList'
import { formatDateTime } from '../../primitives/format'
import { Icon } from '../../primitives/Icon'
import { Stack } from '../../primitives/Layout'
import { StatusBadge, type StatusStyle } from '../../primitives/StatusBadge'
import { Tabs } from '../../primitives/Tabs'
import { Text } from '../../primitives/Text'
import { RuleSentence } from '../RuleSentence'
import type { NotificationClient, NotificationOptions, NotificationOutcome, NotificationRow, NotificationRule, NotificationRuleChange, NotificationRuleForm } from './client'
import { walk } from '../flow/stepModel'
import { ANYONE, NOBODY, emailKind, type Choice, type EmailChoices } from './emailKind'
import { externalsOf } from './emailStep'
import { RuleSteps } from './RuleSteps'
import { TryRule } from './TryRule'
import './notifyHelp'
import { Mark } from '../../primitives/Mark'
import { mark } from '../../primitives/markDef'

const MANAGE = 'notifications.rules.manage'
const OUTCOME: Record<NotificationOutcome, StatusStyle> = {
  QUEUED: { variant: 'info', label: 'Sending' }, SENT: { variant: 'success', label: 'Sent' }, FAILED: { variant: 'danger', label: 'Not sent' },
  SUPPRESSED: { variant: 'warning', label: 'Held back' }, NO_RECIPIENT: { variant: 'warning', label: 'Nobody to tell' },
  UNCONFIRMED: { variant: 'warning', label: 'Not confirmed' },
}
const ERRORS: Record<string, string> = {
  'entity.stale': 'Someone else changed this rule while you were editing it. Close it and open it again to see their change.',
  'notification.no_address': 'There is no e-mail address to send to: {message}',
  'notification.test_tasks_only': 'This rule only opens tasks: there is no mail to test. Use Try to see who would get the task.',
}

const picks = z.array(z.string()).nullable().optional()
const common = { name: z.string().trim().min(1, 'Required').max(200), users: picks, roles: picks, record: picks,
  external: z.string().trim().max(4000).nullable().optional() }
const createSchema = z.object({ event: z.string({ error: 'Pick what happens' }).min(1, 'Pick what happens'), ...common })
  .refine((v) => Boolean(v.users?.length || v.roles?.length || v.record?.length || v.external?.trim()), { message: NOBODY, path: ['users'] })  // as the step builder says of an e-mail step
const updateSchema = z.object({ name: common.name, active: z.boolean() })

const col = columnsOf<NotificationRule>()
const columns: ColumnDef<NotificationRule, unknown>[] = [
  col.text('name', 'Name'),
  { accessorKey: 'sentence', header: 'In words', enableSorting: false, cell: ({ row }) => <Text wrap="clamp2">{row.original.sentence}</Text> },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' }, cell: ({ row: { original: r } }) => (
    !r.offered ? <Mark of={null} title="Its event or channel is no longer offered">No longer offered</Mark>
      : <Mark of="column" tone={r.active ? 'success' : 'neutral'}>{r.active ? 'Active' : 'Inactive'}</Mark>
  ) },
  { accessorKey: 'last_test_status', header: 'Last test', enableSorting: false, cell: ({ row: { original: r } }) => <LastTest rule={r} /> },
]

function LastTest({ rule }: { rule: NotificationRule }) {
  if (!rule.last_test_at) return <Text tone="soft">Not tested</Text>
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {/* the last test is read from the history, not a field of the list: shown only */}
      <Mark of={null}>{(rule.last_test_status && OUTCOME[rule.last_test_status as keyof typeof OUTCOME]?.label) ?? rule.last_test_status}</Mark>
      <Text size="xs" tone="soft">{formatDateTime(rule.last_test_at)}</Text>
    </span>
  )
}

/** What a rule already names, so a person or role that is no longer offered still shows by name. */
const chosen = (rule: NotificationRule, kind: string): Choice[] => rule.recipients.filter((r) => r.kind === kind)
  .map((r) => ({ value: r.id, label: r.active ? r.label : `${r.label} (inactive)` }))
const withChosen = (offered: Choice[], own: Choice[]) => [...offered, ...own.filter((c) => !offered.some((o) => o.value === c.value))]
const list = (v: unknown): string[] => (Array.isArray(v) ? v : [])

/** Whom a rule of this event may name. */
function choicesOf(options: NotificationOptions | undefined, event: unknown, find: EmailChoices['find'], names: Map<string, string>, rule?: NotificationRule): EmailChoices {
  const own = (kind: string) => (rule ? chosen(rule, kind) : [])
  return {
    users: own('user'), find, nameOf: (id) => names.get(id),
    roles: withChosen((options?.roles ?? []).map((r) => ({ value: String(r.id), label: r.label })), own('role')),
    record: withChosen((options?.events.find((e) => e.key === event)?.record ?? []).map((r) => ({ value: r.id, label: r.label })), own('record')),
  }
}

/** New: what happens and whom one e-mail tells; checks and further steps come in the step builder. */
function newFields(options: NotificationOptions | undefined, find: EmailChoices['find'], names: Map<string, string>): FieldSpec[] {
  const events = options?.events ?? []
  const of = (event: unknown) => choicesOf(options, event, find, names)
  return [
    { name: 'event', label: 'When', type: 'select', required: true, placeholder: 'Choose an event…', emptyMessage: 'Choose what the rule waits for', options: events.map((e) => ({ value: e.key, label: e.label })) },
    NAME,
    { name: 'anyone', label: 'Who gets it', type: 'note', section: 'Who is told', note: () => ANYONE },
    { name: 'users', label: 'People', type: 'multiselect', options: [], loadOptions: find, placeholder: 'Type a name…', section: 'Who is told' },
    { name: 'roles', label: 'Everyone with the role', type: 'multiselect', options: of(null).roles, section: 'Who is told' },
    { name: 'record', label: 'From the record', type: 'multiselect', section: 'Who is told', optionsFor: (v) => of(v.event).record,
      showWhen: (v) => of(v.event).record.length > 0 },
    { name: 'external', label: 'External addresses', type: 'textarea', section: 'Who is told', hint: 'E-mail addresses, separated by commas. Each gets a mail of its own.' },
    { name: 'sentence', label: 'In words', type: 'note', section: 'Who is told', note: (v) => {
      const e = events.find((x) => x.key === v.event)
      const words = emailKind(of(v.event)).describe({ users: list(v.users), roles: list(v.roles), record: list(v.record), external: v.external })
      return e ? <RuleSentence live as="span" parts={{ happens: e.happens, steps: { next: null, does: `send e-mail ${words}` } }} /> : null
    } },
  ]
}
const NAME: FieldSpec = { name: 'name', label: 'Rule name', required: true, hint: 'Each mail names the rule that sent it.' }

/** The Steps tab: the names of whom the rule has, kept while it is open. */
function StepsTab({ rule, client, options, find, names }: { rule: NotificationRule; client: NotificationClient; options: NotificationOptions | undefined; find: EmailChoices['find']; names: Map<string, string> }) {
  const canWrite = useCan(MANAGE)
  const choices = useMemo(() => choicesOf(options, rule.event, find, names, rule), [options, find, names, rule])
  return <RuleSteps rule={rule} client={client} options={options} choices={choices} readOnly={!canWrite || !rule.offered} errorMessages={ERRORS} />
}

function RulesList({ client }: { client: NotificationClient }) {
  const canWrite = useCan(MANAGE)
  const options = useLookup(['notification-options', client.rules.basePath], client.options).data
  const [names] = useState(() => new Map<string, string>())
  const find = useCallback(async (q: string) => (await client.people(q)).map((p) => { names.set(p.user_id, p.name); return { value: p.user_id, label: p.name } }), [client, names])
  const fields = useMemo(() => newFields(options, find, names), [options, find, names])
  const test = (r: NotificationRule) => {
    const kinds = new Set(walk(r.steps).flatMap(({ node }) => (node.kind === 'action' ? [node.action] : [])))
    const tasksOnly = kinds.size > 0 && [...kinds].every((k) => k === 'task')
    return { key: 'test', label: 'Send me a test', icon: <Icon icon={Send} />, permission: MANAGE,
      disabled: !r.offered || tasksOnly, errorMessages: ERRORS,
      disabledReason: tasksOnly ? ERRORS['notification.test_tasks_only'] : 'What it waits for is no longer offered.',
      done: `Test on its way to your own address; Last test says how it went${kinds.has('task') ? '. Tasks are not opened by a test' : ''}`,
      onAction: () => client.test(r.id) }
  }
  return (
    <CrudPage<NotificationRule, NotificationRuleForm, NotificationRuleChange>
      title="Rules" singular="rule" client={client.rules} columns={columns} writePermission={MANAGE}
      createSchema={createSchema} updateSchema={updateSchema} fields={fields} openAfterCreate="steps" detailSize="xl"
      editFields={[NAME, { name: 'active', label: 'Active', type: 'checkbox' }]}
      emptyValues={EMPTY} toFormValues={(r) => ({ name: r.name, active: r.active })}
      errorMessages={ERRORS}
      recordTitle={(r) => r.name} recordSubtitle={(r) => r.event_label}
      recordFacts={(r) => {
        const external = externalsOf(r.steps)
        return [
          { label: 'Last test', value: <LastTest rule={r} />, hint: r.last_test_detail ?? undefined },
          ...(external ? [{ label: 'External', value: <SensitiveValue source={client.rules} id={r.id} path="external" label="the external addresses" value={external} /> }] : []),
        ]
      }}
      detailTabs={(r, details) => [
        { id: 'steps', label: 'Steps', render: () => <StepsTab rule={r} client={client} options={options} find={find} names={names} /> },
        ...(canWrite && r.offered ? [{ id: 'try', label: 'Try', saveFirst: 'Save and try', render: () => <TryRule rule={r} client={client} errorMessages={ERRORS} /> }] : []),
        details,
      ]}
      rowActions={(r) => <RowActions actions={[test(r)]} />}
    />
  )
}
const EMPTY = { event: '', name: '', users: [], roles: [], record: [], external: '' }

const h = columnsOf<NotificationRow>()
const TEST = mark('Test', { field: 'test', op: 'eq', value: 'true' })
const TASK = mark('Task', { field: 'channel', op: 'eq', value: 'TASK' })
const historyColumns: ColumnDef<NotificationRow, unknown>[] = [
  h.datetime('at', 'When'),
  { accessorKey: 'outcome', header: 'Outcome', meta: { card: 'badge' }, cell: ({ row }) => <StatusBadge status={row.original.outcome} map={OUTCOME} /> },
  { accessorKey: 'subject', header: 'Subject', meta: { marks: [TEST, TASK] }, cell: ({ row: { original: r } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      {r.test && <Mark of={TEST} tone="info">Test</Mark>}
      {r.channel === 'TASK' && <Mark of={TASK}>Task</Mark>}
      <Text wrap="clamp2">{r.subject ?? r.event_label}</Text>
    </span>
  ) },
  { accessorKey: 'rule_name', header: 'Rule', cell: ({ row }) => row.original.rule_name ?? '—' },
  { accessorKey: 'record_id', header: 'Record', cell: ({ row: { original: r } }) => (r.record_id == null ? '—'
    : <RefLink record={{ type: r.record_type, key: r.record_id }}>#{r.record_id}</RefLink>) },
  { accessorKey: 'people', header: 'Told', enableSorting: false, cell: ({ row: { original: r } }) =>
    <Text wrap="clamp2">{[r.people, r.external].filter(Boolean).join(', ') || '—'}</Text> },
  { accessorKey: 'detail', header: 'Why', enableSorting: false, cell: ({ row: { original: r } }) => <Text wrap="clamp2">{whyOf(r)}</Text> },
]

/** One message in full: a list shows two lines of why it was not sent, here is all of it. */
function MessageSheet({ row: r }: { row: NotificationRow }) {
  const facts: DetailItem[] = [
    ['Event', r.event_label], ['Rule', r.rule_name], ...(r.step ? [['Step of the rule', r.step] satisfies DetailItem] : []), ['Told', r.people], ...(r.external ? [['External addresses', r.external] satisfies DetailItem] : []),
    ['Tries', r.attempts], ['Sent', r.sent_at && formatDateTime(r.sent_at)],
  ]
  return (
    <RecordSheet title={r.subject ?? r.event_label} copyTitle={false} subtitle={formatDateTime(r.at)}
      badges={<StatusBadge status={r.outcome} map={OUTCOME} />}
      tabs={[{ id: 'message', label: 'Message', render: () => (
        <Stack gap={4}>
          {whyOf(r) && <Callout tone={r.outcome === 'SENT' ? 'info' : 'warning'} title="Why">{whyOf(r)}</Callout>}
          <DetailList items={facts} />
        </Stack>
      ) }]} />
  )
}
const WHY: Partial<Record<NotificationOutcome, string>> = {
  UNCONFIRMED: 'The server stopped, or could not write down how it ended: the mail may or may not have been sent.',
  QUEUED: 'It is waiting to be sent, or for its next try.',
}
/** What one can do about it: a mail not sent is not tried again. */
const NEXT: Partial<Record<NotificationOutcome, string>> = { FAILED: 'It is not tried again; ask IT to check the mail server.' }
const whyOf = (r: NotificationRow) => [r.detail ?? WHY[r.outcome], NEXT[r.outcome]].filter(Boolean).map((s) => (s!.endsWith('.') ? s : `${s}.`)).join(' ')

export interface NotificationsPageProps {
  client: NotificationClient
  rules?: boolean
  history?: boolean
}

/** Notifications (uniops_base/notifications): the **Rules** tab — when this happens, do these steps, each rule in
 *  one sentence, with a test sent to oneself and Try on a real record — and the **History** tab: what was made, and whether it was sent. The app
 *  says which tabs this person has (`rules`: `notifications.rules.read`, `history`: `notifications.history.read`); the
 *  server still checks each read. */
export function NotificationsPage({ client, rules = true, history = true }: NotificationsPageProps) {
  const items = [
    ...(rules ? [{ value: 'rules', label: 'Rules', content: <RulesList client={client} /> }] : []),
    ...(history ? [{ value: 'history', label: 'History', content: (
      <ListPage<NotificationRow> resource={client.history} title="History" columns={historyColumns} help="notifications.history"
        emptyTitle="Nobody was told anything yet" renderDetail={(r) => <MessageSheet row={r} />} emptyText="A rule writes here each time what it waits for happens." />) }] : []),
  ]
  if (items.length === 0) return <Text tone="soft">You may not see the notifications.</Text>
  if (items.length === 1) return items[0].content
  return <Tabs ariaLabel="Notifications" defaultValue={items[0].value} items={items} />
}
