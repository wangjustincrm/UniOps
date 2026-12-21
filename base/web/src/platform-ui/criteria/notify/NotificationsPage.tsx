import { useMemo } from 'react'
import { Send } from 'lucide-react'
import { z } from 'zod'
import { CrudPage } from '../../patterns/CrudPage'
import { ListPage } from '../../patterns/ListPage'
import { useCan } from '../../patterns/permissions'
import { RefLink } from '../../patterns/RefLink'
import { RowActions } from '../../patterns/RowActions'
import type { FieldSpec } from '../../patterns/SchemaForm'
import { SensitiveValue } from '../../patterns/SensitiveValue'
import { useLookup } from '../../patterns/useRecord'
import { columnsOf } from '../../primitives/columns'
import type { ColumnDef } from '../../primitives/DataTable'
import { formatDateTime } from '../../primitives/format'
import { Icon } from '../../primitives/Icon'
import { Badge } from '../../primitives/shell'
import { StatusBadge, type StatusStyle } from '../../primitives/StatusBadge'
import { Tabs } from '../../primitives/Tabs'
import { Text } from '../../primitives/Text'
import { RuleSentence } from '../RuleSentence'
import type { NotificationClient, NotificationOptions, NotificationOutcome, NotificationRow, NotificationRule, NotificationRuleForm } from './client'
import { tellWords } from './tell'
import './notifyHelp'

const MANAGE = 'notifications.rules.manage'
const OUTCOME: Record<NotificationOutcome, StatusStyle> = {
  QUEUED: { variant: 'info', label: 'Sending' }, SENT: { variant: 'success', label: 'Sent' }, FAILED: { variant: 'danger', label: 'Not sent' },
  SUPPRESSED: { variant: 'warning', label: 'Held back' }, NO_RECIPIENT: { variant: 'warning', label: 'Nobody to tell' },
  UNCONFIRMED: { variant: 'warning', label: 'Not confirmed' },
}
const ERRORS: Record<string, string> = {
  'notification.no_recipients': 'Say who is told: at least one person, role or address.',
  'notification.no_address': 'There is no e-mail address to send to: {message}',
}

const picks = z.array(z.string()).nullable().optional()
const common = { name: z.string().trim().min(1, 'Required').max(200), users: picks, roles: picks, record: picks,
  external: z.string().trim().max(4000).nullable().optional() }
const createSchema = z.object({ event: z.string({ error: 'Pick what happens' }).min(1, 'Pick what happens'), ...common })
const updateSchema = z.object({ ...common, active: z.boolean() })

const col = columnsOf<NotificationRule>()
const columns: ColumnDef<NotificationRule, unknown>[] = [
  col.text('name', 'Name'),
  { accessorKey: 'sentence', header: 'In words', enableSorting: false, cell: ({ row }) => <Text wrap="clamp2">{row.original.sentence}</Text> },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' }, cell: ({ row: { original: r } }) => (
    <Badge variant={!r.offered ? 'warning' : r.active ? 'success' : 'neutral'}>{!r.offered ? 'No longer offered' : r.active ? 'Active' : 'Inactive'}</Badge>
  ) },
  { accessorKey: 'last_test_status', header: 'Last test', enableSorting: false, cell: ({ row: { original: r } }) => <LastTest rule={r} /> },
]

function LastTest({ rule }: { rule: NotificationRule }) {
  if (!rule.last_test_at) return <Text tone="soft">Not tested</Text>
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <StatusBadge status={rule.last_test_status} map={OUTCOME} />
      <Text size="xs" tone="soft">{formatDateTime(rule.last_test_at)}</Text>
    </span>
  )
}

/** The choices a rule already has, so a person or role that is no longer offered still shows by name. */
const chosen = (rule: NotificationRule | null, kind: string) => (rule?.recipients ?? []).filter((r) => r.kind === kind)
  .map((r) => ({ value: r.id, label: r.active ? r.label : `${r.label} (inactive)` }))

function withChosen(options: { value: string; label: string }[], rules: NotificationRule[], kind: string) {
  const known = new Set(options.map((o) => o.value))
  const out = [...options]
  for (const c of rules.flatMap((r) => chosen(r, kind))) if (!known.has(c.value)) { known.add(c.value); out.push(c) }
  return out
}

function useFields(options: NotificationOptions | undefined, people: { user_id: string; name: string }[], rules: NotificationRule[]) {
  return useMemo(() => {
    const events = options?.events ?? []
    const users = withChosen(people.map((p) => ({ value: p.user_id, label: p.name })), rules, 'user')
    const roles = withChosen((options?.roles ?? []).map((r) => ({ value: String(r.id), label: r.label })), rules, 'role')
    const recordOf = (event: unknown) => (events.find((e) => e.key === event)?.record ?? []).map((r) => ({ value: r.id, label: r.label }))
    const labels = (all: { value: string; label: string }[], v: unknown) =>
      (Array.isArray(v) ? v : []).map((x) => all.find((o) => o.value === x)?.label).filter((x): x is string => !!x)
    const fields: FieldSpec[] = [
      { name: 'event', label: 'When', type: 'select', required: true, options: withGone(events, rules) },
      { name: 'name', label: 'Rule name', required: true, hint: 'Each mail names the rule that sent it.' },
      { name: 'users', label: 'People', type: 'multiselect', options: users, section: 'Who is told' },
      { name: 'roles', label: 'Everyone with the role', type: 'multiselect', options: roles, section: 'Who is told' },
      { name: 'record', label: 'From the record', type: 'multiselect', section: 'Who is told', optionsFor: (v) => recordOf(v.event),
        showWhen: (v) => recordOf(v.event).length > 0 || (Array.isArray(v.record) && v.record.length > 0) },
      { name: 'external', label: 'External addresses', type: 'textarea', section: 'Who is told',
        hint: 'E-mail addresses, separated by commas. They get a mail of their own. A masked one left as it is stays.' },
      { name: 'sentence', label: 'In words', type: 'note', section: 'Who is told', note: (v) => {
        const e = events.find((x) => x.key === v.event)
        return e ? <RuleSentence live as="span" parts={{ happens: e.happens, tell: tellWords({ users: labels(users, v.users),
          roles: labels(roles, v.roles), record: labels(recordOf(v.event), v.record), external: v.external }) }} /> : null
      } },
    ]
    return fields
  }, [options, people, rules])
}

/** The events offered, and those of the rules here that are not any more. */
function withGone(events: NotificationOptions['events'], rules: NotificationRule[]) {
  const out = events.map((e) => ({ value: e.key, label: e.label }))
  for (const r of rules) if (!out.some((o) => o.value === r.event)) out.push({ value: r.event, label: r.event_label })
  return out
}

function RulesList({ client }: { client: NotificationClient }) {
  const manage = useCan(MANAGE)
  const options = useLookup(['notification-options', client.rules.basePath], client.options)
  const people = useLookup(manage ? ['notification-people', client.rules.basePath] : null, client.people)
  const saved = useLookup(['notification-rules-named', client.rules.basePath], () => client.rules.list(NAMED))
  const fields = useFields(options.data, people.data ?? NONE, saved.data?.items ?? NO_RULES)
  const test = (r: NotificationRule) => ({ key: 'test', label: 'Send me a test', icon: <Icon icon={Send} />, permission: MANAGE,
    disabled: !r.offered, disabledReason: 'What it waits for is no longer offered.', errorMessages: ERRORS,
    done: 'Test on its way to your own address; Last test says how it went', onAction: () => client.test(r.id) })
  return (
    <CrudPage<NotificationRule, NotificationRuleForm, NotificationRuleForm>
      title="Rules" singular="rule" client={client.rules} columns={columns} writePermission={MANAGE}
      createSchema={createSchema} updateSchema={updateSchema} fields={fields}
      editFields={[...fields, { name: 'active', label: 'Active', type: 'checkbox' }]} immutableOnEdit={['event']}
      emptyValues={EMPTY}
      toFormValues={(r) => ({ event: r.event, name: r.name, external: r.external ?? '', active: r.active,
        users: chosen(r, 'user').map((c) => c.value), roles: chosen(r, 'role').map((c) => c.value), record: chosen(r, 'record').map((c) => c.value) })}
      errorMessages={ERRORS}
      recordTitle={(r) => r.name} recordSubtitle={(r) => r.sentence}
      recordFacts={(r) => [
        { label: 'Last test', value: <LastTest rule={r} />, hint: r.last_test_detail ?? undefined },
        ...(r.external ? [{ label: 'External', value: <SensitiveValue source={client.rules} id={r.id} path="external" label="the external addresses" value={r.external} /> }] : []),
      ]}
      rowActions={(r) => <RowActions actions={[test(r)]} />}
    />
  )
}
const NAMED = { page: 1, pageSize: 200 }
const NONE: { user_id: string; name: string }[] = []
const NO_RULES: NotificationRule[] = []
const EMPTY = { event: '', name: '', users: [], roles: [], record: [], external: '' }

const h = columnsOf<NotificationRow>()
const historyColumns: ColumnDef<NotificationRow, unknown>[] = [
  h.datetime('at', 'When'),
  { accessorKey: 'outcome', header: 'Outcome', meta: { card: 'badge' }, cell: ({ row }) => <StatusBadge status={row.original.outcome} map={OUTCOME} /> },
  { accessorKey: 'subject', header: 'Subject', cell: ({ row: { original: r } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      {r.test && <Badge variant="info">Test</Badge>}
      <Text wrap="clamp2">{r.subject ?? r.event_label}</Text>
    </span>
  ) },
  { accessorKey: 'rule_name', header: 'Rule', cell: ({ row }) => row.original.rule_name ?? '—' },
  { accessorKey: 'record_id', header: 'Record', cell: ({ row: { original: r } }) => (r.record_id == null ? '—'
    : <RefLink record={{ type: r.record_type, key: r.record_id }}>#{r.record_id}</RefLink>) },
  { accessorKey: 'people', header: 'Told', enableSorting: false, cell: ({ row: { original: r } }) =>
    <Text wrap="clamp2">{[r.people, r.external].filter(Boolean).join(', ') || '—'}</Text> },
  { accessorKey: 'detail', header: 'Why', enableSorting: false, cell: ({ row }) => <Text wrap="clamp2">{row.original.detail ?? ''}</Text> },
]

/** Notifications (uniops_base/notifications): the **Rules** tab — when this happens, e-mail these people, each rule in
 *  one sentence, with a test sent to oneself — and the **History** tab: what was made, and whether it was sent. The app
 *  says which tabs this person has (`rules`: `notifications.rules.read`, `history`: `notifications.history.read`); the
 *  server still checks each read. */
export function NotificationsPage({ client, rules = true, history = true }: { client: NotificationClient; rules?: boolean; history?: boolean }) {
  const items = [
    ...(rules ? [{ value: 'rules', label: 'Rules', content: <RulesList client={client} /> }] : []),
    ...(history ? [{ value: 'history', label: 'History', content: (
      <ListPage<NotificationRow> resource={client.history} title="History" columns={historyColumns} help="notifications.history"
        emptyTitle="Nobody was told anything yet" emptyText="A rule writes here each time what it waits for happens." />) }] : []),
  ]
  if (items.length === 0) return <Text tone="soft">You may not see the notifications.</Text>
  if (items.length === 1) return items[0].content
  return <Tabs ariaLabel="Notifications" defaultValue={items[0].value} items={items} />
}
