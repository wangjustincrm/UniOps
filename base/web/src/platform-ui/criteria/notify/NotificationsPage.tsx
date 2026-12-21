import { useMemo, useState } from 'react'
import { Send } from 'lucide-react'
import { z } from 'zod'
import { CrudPage } from '../../patterns/CrudPage'
import { ListPage } from '../../patterns/ListPage'
import { RecordSheet } from '../../patterns/RecordSheet'
import { RefLink } from '../../patterns/RefLink'
import { RowActions } from '../../patterns/RowActions'
import type { FieldSpec } from '../../patterns/SchemaForm'
import { SensitiveValue } from '../../patterns/SensitiveValue'
import { useLookup } from '../../patterns/useRecord'
import { Callout } from '../../primitives/Callout'
import { columnsOf } from '../../primitives/columns'
import type { ColumnDef } from '../../primitives/DataTable'
import { DetailList, type DetailItem } from '../../primitives/DetailList'
import { formatDateTime } from '../../primitives/format'
import { Icon } from '../../primitives/Icon'
import { Stack } from '../../primitives/Layout'
import { Badge } from '../../primitives/shell'
import { StatusBadge, type StatusStyle } from '../../primitives/StatusBadge'
import { Tabs } from '../../primitives/Tabs'
import { Text } from '../../primitives/Text'
import { RuleSentence } from '../RuleSentence'
import { emailWords } from '../sentence'
import type { NotificationClient, NotificationOptions, NotificationOutcome, NotificationRow, NotificationRule, NotificationRuleForm } from './client'
import { externalsOf, onlyEmail, whoOf } from './emailStep'
import { tellWords } from './tell'
import './notifyHelp'

const MANAGE = 'notifications.rules.manage'
const OUTCOME: Record<NotificationOutcome, StatusStyle> = {
  QUEUED: { variant: 'info', label: 'Sending' }, SENT: { variant: 'success', label: 'Sent' }, FAILED: { variant: 'danger', label: 'Not sent' },
  SUPPRESSED: { variant: 'warning', label: 'Held back' }, NO_RECIPIENT: { variant: 'warning', label: 'Nobody to tell' },
  UNCONFIRMED: { variant: 'warning', label: 'Not confirmed' },
}
const ERRORS: Record<string, string> = {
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

interface Choice { value: string; label: string }

/** What a rule already names, so a person or role that is no longer offered still shows by name. */
const chosen = (rule: NotificationRule | undefined, kind: string): Choice[] => (rule?.recipients ?? []).filter((r) => r.kind === kind)
  .map((r) => ({ value: r.id, label: r.active ? r.label : `${r.label} (inactive)` }))
const withChosen = (offered: Choice[], own: Choice[]) => [...offered, ...own.filter((c) => !offered.some((o) => o.value === c.value))]

/** The form's fields: of a new rule, or of `rule`, whose own people, roles and event keep their names. `names`: the
 *  people found by typing, for the sentence. */
function fieldsOf(options: NotificationOptions | undefined, client: NotificationClient, names: Map<string, string>, rule?: NotificationRule): FieldSpec[] {
  const events = options?.events ?? []
  const roles = withChosen((options?.roles ?? []).map((r) => ({ value: String(r.id), label: r.label })), chosen(rule, 'role'))
  const users = chosen(rule, 'user')
  const recordOf = (event: unknown) => withChosen((events.find((e) => e.key === event)?.record ?? []).map((r) => ({ value: r.id, label: r.label })), chosen(rule, 'record'))
  const list = (v: unknown): string[] => (Array.isArray(v) ? v : [])
  const said = (from: Choice[], v: unknown) => list(v).map((x) => from.find((o) => o.value === x)?.label ?? names.get(x) ?? '…')
  const find = async (q: string) => (await client.people(q)).map((p) => { names.set(p.user_id, p.name); return { value: p.user_id, label: p.name } })
  const hidden = rule && externalsOf(rule.steps)?.split(',')[0].trim()
  const several = !!rule && !onlyEmail(rule.steps)
  const who: FieldSpec[] = several ? [] : [
    { name: 'users', label: 'People', type: 'multiselect', options: users, loadOptions: find, placeholder: 'Type a name…', section: 'Who is told' },
    { name: 'roles', label: 'Everyone with the role', type: 'multiselect', options: roles, section: 'Who is told' },
    { name: 'record', label: 'From the record', type: 'multiselect', section: 'Who is told', optionsFor: (v) => recordOf(v.event),
      showWhen: (v) => recordOf(v.event).length > 0 },
    { name: 'external', label: 'External addresses', type: 'textarea', section: 'Who is told',
      hint: hidden ? `Hidden addresses (${hidden}) stay as they are unless you change them.` : 'E-mail addresses, separated by commas. They get a mail of their own.' },
  ]
  return [
    { name: 'event', label: 'When', type: 'select', required: true,
      options: withChosen(events.map((e) => ({ value: e.key, label: e.label })), rule ? [{ value: rule.event, label: rule.event_label }] : []) },
    { name: 'name', label: 'Rule name', required: true, hint: 'Each mail names the rule that sent it.' },
    ...who,
    { name: 'sentence', label: 'In words', type: 'note', section: 'Who is told', note: (v) => {
      if (several) return rule.sentence
      const e = events.find((x) => x.key === v.event)
      return e ? <RuleSentence live as="span" parts={{ happens: e.happens, steps: { next: null, does: emailWords(tellWords({ users: said(users, v.users),
        roles: said(roles, v.roles), record: said(recordOf(v.event), v.record), external: v.external })) } }} /> : null
    } },
  ]
}

function RulesList({ client }: { client: NotificationClient }) {
  const options = useLookup(['notification-options', client.rules.basePath], client.options).data
  const [names] = useState(() => new Map<string, string>())
  const fields = useMemo(() => fieldsOf(options, client, names), [options, client, names])
  const test = (r: NotificationRule) => ({ key: 'test', label: 'Send me a test', icon: <Icon icon={Send} />, permission: MANAGE,
    disabled: !r.offered, disabledReason: 'What it waits for is no longer offered.', errorMessages: ERRORS,
    done: 'Test on its way to your own address; Last test says how it went', onAction: () => client.test(r.id) })
  return (
    <CrudPage<NotificationRule, NotificationRuleForm, NotificationRuleForm>
      title="Rules" singular="rule" client={client.rules} columns={columns} writePermission={MANAGE}
      createSchema={createSchema} updateSchema={updateSchema} fields={fields} immutableOnEdit={['event']}
      editFields={(r) => [...fieldsOf(options, client, names, r), { name: 'active', label: 'Active', type: 'checkbox' }]}
      emptyValues={EMPTY}
      toFormValues={(r) => {
        const step = onlyEmail(r.steps)
        const who = step ? whoOf(step) : EMPTY
        return { ...who, external: who.external ?? '', event: r.event, name: r.name, active: r.active }
      }}
      errorMessages={ERRORS}
      recordTitle={(r) => r.name} recordSubtitle={(r) => r.sentence}
      recordFacts={(r) => [
        { label: 'Last test', value: <LastTest rule={r} />, hint: r.last_test_detail ?? undefined },
        ...(externalsOf(r.steps) ? [{ label: 'External', value: <SensitiveValue source={client.rules} id={r.id} path="external" label="the external addresses" value={externalsOf(r.steps)} /> }] : []),
      ]}
      rowActions={(r) => <RowActions actions={[test(r)]} />}
    />
  )
}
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
          {(r.detail || WHY[r.outcome]) && <Callout tone={r.outcome === 'SENT' ? 'info' : 'warning'} title="Why">{r.detail ?? WHY[r.outcome]}</Callout>}
          <DetailList items={facts} />
        </Stack>
      ) }]} />
  )
}
const WHY: Partial<Record<NotificationOutcome, string>> = {
  UNCONFIRMED: 'The server stopped, or could not write down how it ended: the mail may or may not have been sent.',
  QUEUED: 'It is waiting to be sent, or for its next try.',
}

/** Notifications (uniops_base/notifications): the **Rules** tab — when this happens, e-mail these people, each rule in
 *  one sentence, with a test sent to oneself — and the **History** tab: what was made, and whether it was sent. The app
 *  says which tabs this person has (`rules`: `notifications.rules.read`, `history`: `notifications.history.read`); the
 *  server still checks each read. */
export function NotificationsPage({ client, rules = true, history = true }: { client: NotificationClient; rules?: boolean; history?: boolean }) {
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
