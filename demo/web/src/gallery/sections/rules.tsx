import { useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  Checkbox, CriteriaEditor, FlowList, FlowView, MultiChoice, RecordStatus, RuleSentence, Stack, StateBadge, StatusHistory, StepBuilder, Text, WorkflowAdmin, WorkflowOverview,
  NoticeScope, OpenRecordProvider, PermissionProvider,
  describeCriteria, ruleSentence, toGroup, toNode,
  type ActionOut, type ActionRunBody, type AuditEntry, type CriteriaGroup, type FlowItem, type FlowState, type FlowTransition,
  type OpenTransition, type StepActionKind, type StepNode, type RuleFieldInfo, type RuleParts, type WorkflowMeta,
} from '@uniops/base-ui'
import { Mail } from 'lucide-react'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { workflowMemory } from '../workflowMemory'

// The rule and workflow components (docs/design/components.md) on made-up fields: what a record type's /meta gives.

const FIELDS = [
  { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq', 'in', 'is_empty'], variables: [
    { name: 'me.user_id', label: 'Me', many: false, ops: ['eq', 'in'] }],
    choices: [{ value: 'u1', label: 'Dana Clarke' }, { value: 'u2', label: 'Sam Lee' }] },
  { name: 'stage', label: 'Stage', kind: 'enum', tree: null, ops: ['eq', 'in', 'is_empty'], variables: [],
    choices: [{ value: 'new', label: 'New' }, { value: 'open', label: 'Open' }, { value: 'won', label: 'Won' }] },
  { name: 'amount', label: 'Amount', kind: 'number', tree: null, ops: ['gt', 'gte', 'lt', 'lte', 'between', 'is_empty'],
    choices: [], variables: [], currency: 'CAD', help: 'The total before tax.' },
  { name: 'due', label: 'Due', kind: 'date', tree: null, ops: ['eq', 'gt', 'gte', 'lt', 'lte', 'between', 'is_empty'], choices: [],
    variables: [{ name: 'today', label: 'Today', many: false, ops: ['eq', 'gt', 'gte', 'lt', 'lte'] }] },
  { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['eq', 'in', 'contains', 'starts_with', 'is_empty'], choices: [], variables: [] },
] as RuleFieldInfo[]

const START = toGroup({ any: [
  { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } },
  { all: [{ field: 'amount', op: 'gte', value: 1000 }, { field: 'due', op: 'lt', value: { var: 'today', days: 7 } }] },
] })

/** A made-up count: a number that moves with the condition, after a short wait (as a server would answer). */
const count = async (n: unknown) => {
  await new Promise((r) => setTimeout(r, 150))
  return JSON.stringify(n).length % 97
}

function EditorSample() {
  const [g, setG] = useState<CriteriaGroup>(START)
  return (
    <Stack gap={2}>
      <CriteriaEditor value={g} onChange={setG} fields={FIELDS} maxDepth={1} showProblem count={count} />
      <Text size="sm">In words: {describeCriteria(toNode(g), FIELDS)}</Text>
    </Stack>
  )
}

/** "What this rule does": the sentence follows the criteria as they are edited, and the who list stops at two names. */
function SentenceSample() {
  const [g, setG] = useState<CriteriaGroup>(toGroup({ field: 'amount', op: 'gte', value: 1000 }))
  const [many, setMany] = useState(false)
  const who = many ? ['Sales managers', 'Finance', 'Directors', 'Auditors'] : ['Sales managers']
  return (
    <Stack gap={2}>
      <RuleSentence live parts={{ who, verb: 'approve', one: 'order', many: 'orders', from: ['Submitted', 'Returned'],
        criteria: toNode(g), reason: 'required', then: ['the customer is told'] }} fields={FIELDS} />
      <Checkbox checked={many} onCheckedChange={(v) => setMany(v === true)} label="Four roles may approve" />
      <CriteriaEditor value={g} onChange={setG} fields={FIELDS} maxDepth={1} notes={false} />
    </Stack>
  )
}

// A made-up order flow: who and the sentence come from the same parts RuleSentence reads.
const ORDER_STATES: FlowState[] = [
  { key: 'draft', label: 'Draft' }, { key: 'submitted', label: 'Submitted' }, { key: 'returned', label: 'Returned' },
  { key: 'approved', label: 'Approved' }, { key: 'shipped', label: 'Shipped', final: true }, { key: 'cancelled', label: 'Cancelled', final: true },
]
const ORDER_PARTS: Record<string, { label: string; from: string[]; to: string; parts: Omit<RuleParts, 'one' | 'many'> }> = {
  submit: { label: 'Submit', from: ['draft', 'returned'], to: 'submitted', parts: { who: ['Sales staff'], verb: 'submit' } },
  approve: { label: 'Approve', from: ['submitted'], to: 'approved', parts: { who: ['Sales managers'], verb: 'approve',
    criteria: { field: 'amount', op: 'lt', value: 50000 } } },
  return: { label: 'Return for edit', from: ['submitted'], to: 'returned', parts: { who: ['Sales managers'], verb: 'return', reason: 'required' } },
  ship: { label: 'Ship', from: ['approved'], to: 'shipped', parts: { system: true, verb: 'ship', then: ['the customer is told'] } },
  cancel: { label: 'Cancel', from: ['draft', 'submitted', 'returned', 'approved'], to: 'cancelled',
    parts: { who: ['Sales staff', 'Sales managers', 'Finance', 'Directors'], verb: 'cancel', reason: 'required' } },
}
const label = (key: string) => ORDER_STATES.find((s) => s.key === key)?.label ?? key
const ORDER_MOVES: FlowTransition[] = Object.entries(ORDER_PARTS).map(([id, t]) => {
  const parts: RuleParts = { ...t.parts, one: 'order', many: 'orders', from: t.from.map(label) }
  return { id, label: t.label, from: t.from, to: t.to, system: t.parts.system,
    who: t.parts.system ? undefined : t.parts.who?.join(', '), sentence: ruleSentence(parts, FIELDS) }
})

function FlowSample() {
  const [chosen, setChosen] = useState<FlowItem | null>(null)
  const move = chosen?.kind === 'transition' ? ORDER_MOVES.find((t) => t.id === chosen.id) : null
  const state = chosen?.kind === 'state' ? ORDER_STATES.find((s) => s.key === chosen.key) : null
  return (
    <Stack gap={2}>
      <FlowView states={ORDER_STATES} transitions={ORDER_MOVES} current="submitted" onSelect={setChosen} label="Order workflow" />
      <Text size="sm" data-flow-chosen>
        {move ? `${move.label}: ${move.sentence}` : state ? `${state.label}: ${ORDER_MOVES.filter((t) => t.from.includes(state.key)).length} ways out.`
          : 'Choose a box, an arrow or a line of the list.'}
      </Text>
    </Stack>
  )
}

// A made-up contact workflow, as /meta gives it (capabilities.workflow): Lead → Active → Archived.
const part = (verb: string, from: string[], reason: 'none' | 'optional' | 'required' = 'none') =>
  ({ verb, one: 'contact', many: 'contacts', from, criteria: null, reason, then: [], system: false })
const CONTACT_FLOW: WorkflowMeta = {
  name: 'contact', field: 'status',
  states: [
    { key: 'lead', label: 'Lead', tone: 'info', help: 'Someone we may work with: not a customer yet.', final: false, flags: [] },
    { key: 'active', label: 'Active', tone: 'success', help: 'A customer or partner we work with now.', final: false, flags: [] },
    { key: 'archived', label: 'Archived', tone: 'neutral', help: 'No longer worked with; kept for the record.', final: true, flags: [] },
  ],
  transitions: [
    { id: 'activate', label: 'Activate', from: ['lead'], to: 'active', key: 'contacts.manage', reason: 'optional', confirm: null,
      sends: null, system: false, parts: part('activate', ['Lead'], 'optional') },
    { id: 'archive', label: 'Archive', from: ['lead', 'active'], to: 'archived', key: 'contacts.manage', reason: 'required',
      confirm: 'It leaves the contact lists; its history stays.', sends: null, system: false,
      parts: part('archive', ['Lead', 'Active'], 'required') },
  ],
}
const CONTACT_WHO = { activate: ['Contacts editor'], archive: ['Contacts editor', 'Team lead', 'Field delegate'] }

/** A record's status bar and its history: a move runs (here, made up) and the history grows. */
function StatusSample() {
  const [state, setState] = useState('lead')
  const [entries, setEntries] = useState<AuditEntry[]>([{ id: 1, at: '2026-12-01T14:00:00Z', user_name: 'Dana Clarke',
    action: 'create', before: null, after: { status: 'lead' }, reason: null }])
  const record = { id: 1, version: entries.length, name: 'Ada Lovelace' }
  const open: OpenTransition[] = CONTACT_FLOW.transitions.filter((t) => t.from.includes(state)).map((t) => ({
    id: t.id, label: t.label, to: t.to, reason: t.reason, allowed: true, why_not: null }))
  const host = {
    name: (r: { name: string }) => r.name,
    run: async (id: string, body: ActionRunBody): Promise<ActionOut> => {
      const t = CONTACT_FLOW.transitions.find((x) => x.id === id)!
      if (!body.dry_run) {
        setEntries((e) => [{ id: e.length + 1, at: '2026-12-18T15:00:00Z', user_name: 'you', action: 'update',
          before: { status: state }, after: { status: t.to }, reason: body.reason ? `${t.label}: ${body.reason}` : t.label }, ...e])
        setState(t.to)
      }
      return { action: id, dry_run: !!body.dry_run, results: [{ id: 1, status: 'done' }], counts: { done: 1, skipped: 0, failed: 0 } }
    },
  }
  return (
    <Stack gap={3}>
      <RecordStatus workflow={CONTACT_FLOW} state={state} transitions={open} record={record} host={host} who={CONTACT_WHO} entries={entries} />
      <StatusHistory workflow={CONTACT_FLOW} entries={entries} />
    </Stack>
  )
}

/** Its own query cache: the roles here are made up, and share no answer with the gallery's other samples. */
function AdminSample() {
  const [m] = useState(() => ({ ...workflowMemory(CONTACT_FLOW, FIELDS), queries: new QueryClient() }))
  return (
    <QueryClientProvider client={m.queries}><PermissionProvider can={() => true}><OpenRecordProvider navigate={() => {}}><NoticeScope>
      <WorkflowAdmin client={m.client} workflow={m.workflow} recordType={m.recordType} records={m.records} label="Contact workflow, with its roles" />
    </NoticeScope></OpenRecordProvider></PermissionProvider></QueryClientProvider>
  )
}

// A made-up rule, built in memory: two checks one after the other, each with its Then, and three e-mails.
const TELL = [{ value: 'owner', label: 'the owner' }, { value: 'manager', label: "the owner's manager" }, { value: 'finance', label: 'the finance desk' }]
const told = (config: Record<string, unknown>) => (Array.isArray(config.to) ? config.to as string[] : [])
const EMAIL: StepActionKind = {
  key: 'email', label: 'Send e-mail', icon: <Mail className="h-4 w-4" />,
  help: 'Sends one e-mail to each person chosen, with a link to the record.',
  describe: (c) => (told(c).length ? `to ${told(c).map((v) => TELL.find((t) => t.value === v)?.label ?? v).join(' and ')}` : 'to nobody yet'),
  problem: (c) => (told(c).length ? null : 'Choose who gets it.'),
  first: { to: [] },
  editor: ({ config, onChange }) => (
    <Stack gap={2}>
      <Text size="sm" weight="semibold">Who gets it?</Text>
      <MultiChoice display="checkboxes" label="Who gets it" options={TELL} values={told(config)} onChange={(to) => onChange({ ...config, to })} />
    </Stack>
  ),
}
const STEPS: StepNode = {
  id: 's1', kind: 'check',
  criteria: { all: [{ any: [{ field: 'stage', op: 'eq', value: 'won' }, { field: 'stage', op: 'eq', value: 'open' }] },
    { field: 'amount', op: 'gte', value: 25000 }] },
  then: { id: 's2', kind: 'action', action: 'email', config: { to: ['manager', 'finance'] }, next: null },
  otherwise: {
    id: 's3', kind: 'check',
    criteria: { all: [{ field: 'stage', op: 'in', value: ['new', 'open'] }, { field: 'due', op: 'lt', value: { var: 'today' } },
      { field: 'city', op: 'contains', value: 'York' }, { field: 'owner_id', op: 'in', value: ['u1', 'u2'] }] },
    then: { id: 's4', kind: 'action', action: 'email', config: { to: ['owner'] },
      next: { id: 's5', kind: 'action', action: 'email', config: { to: ['manager'] }, next: null } },
    otherwise: null,
  },
}
const WHEN = { title: 'When an order is changed', help: 'Each time someone saves a change to an order.' }

function StepsSample() {
  const [steps, setSteps] = useState<StepNode | null>(STEPS)
  const [saved, setSaved] = useState<StepNode | null>(STEPS)
  return (
    <Stack gap={4}>
      <StepBuilder value={steps} onChange={setSteps} start={WHEN} fields={FIELDS} actions={[EMAIL]} label="Steps of the made-up rule"
        onSave={async (s) => { await new Promise((r) => setTimeout(r, 300)); setSaved(s) }} />
      <Text size="sm" weight="semibold">The same, read-only: what was saved last</Text>
      <StepBuilder readOnly value={saved} start={WHEN} fields={FIELDS} actions={[EMAIL]} label="Saved steps of the made-up rule" />
    </Stack>
  )
}

export const rules: GallerySection = {
  id: 'rules',
  title: 'Rules and workflow',
  intro: 'The one editor for criteria: data access, notification rules and workflow transitions all use it. Lines '
    + 'combine with All of / Any of / None of, each value is picked by the field\'s kind, and a short note under each '
    + 'choice says what it means. A record type\'s fields come from the server, never written in a page.',
  shows: ['CriteriaEditor', 'RuleSentence', 'FlowView', 'FlowList', 'StateBadge', 'RecordStatus', 'StatusHistory', 'WorkflowOverview', 'WorkflowAdmin', 'StepBuilder'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="CriteriaEditor" use="Edit criteria: one level of groups (as a transition or a notification rule uses it), money in its currency, Move up / Move down in a line's menu, what is missing in words, and how many records match">
        <EditorSample />
      </Sample>
      <Sample name="RuleSentence" use="What a rule does, in one sentence made from its parts (never written by hand): who, the verb, from which states, for which records, a reason. The same words on the server (the audit log, e-mails). At most two names, then &quot;and N more&quot;">
        <SentenceSample />
      </Sample>
      <Sample name="FlowView" use="A workflow: the diagram (states as boxes, moves as arrows, read-only; zoom and fit are buttons) beside the same flow as a list. The current state is marked on both; choosing a box, an arrow or a list line gives its detail. On a phone the diagram waits behind Show diagram and the list is the way to read it">
        <FlowSample />
      </Sample>
      <Sample name="FlowList" use="The same flow as plain words alone (a record's side panel, a narrow place). A state no move leads to, or one that is stuck though not final, is flagged in words">
        <FlowList label="A flow with problems" states={[{ key: 'new', label: 'New' }, { key: 'held', label: 'Held' }, { key: 'old', label: 'Old', final: true }]}
          transitions={[{ id: 'hold', label: 'Hold', from: ['new'], to: 'held', who: 'Desk staff' }]} />
      </Sample>
      <Sample name="StateBadge" use="A state in its workflow's words and tone: a list's Status column. A record's own page uses RecordStatus">
        <div className="flex gap-2">{CONTACT_FLOW.states.map((s) => <StateBadge key={s.key} workflow={CONTACT_FLOW} state={s.key} />)}</div>
      </Sample>
      <Sample name="RecordStatus" use="A record's state and its next steps: the badge (its help behind the i), then the moves out of it as buttons, each with its sentence as the hint; one you may not take is greyed in ⋯ with why. A move asks to confirm, with a reason where it needs one. StatusHistory below says each move: who, when, from → to, why">
        <StatusSample />
      </Sample>
      <Sample name="WorkflowOverview" use="A record type's workflow for its administrators: the diagram beside the list, and what is chosen in words: a state's help and its ways out; a move's sentence, its permission and what it asks for. Read-only: the module declares the states and moves">
        <WorkflowOverview workflow={CONTACT_FLOW} who={CONTACT_WHO} label="Contact workflow"
          keyLabel={(k) => (k === 'contacts.manage' ? 'Manage contacts' : k)} />
      </Sample>
      <Sample name="WorkflowAdmin" use="The same, on an administrator's page: under a chosen move, which records each role may take it on. A move with criteria of its own is edited there, one role at a time, and saved with a reason: it is the row on the role's Access tab, not a second setting. A move without says it follows Edit, with the way to that tab. Each state says how many records stand there, a click from the list; and a person can be chosen, to read which steps they may take and why not">
        <AdminSample />
      </Sample>
      <Sample name="StepBuilder" use="Build the steps of a rule: checks that part the ways (Then / Otherwise) and actions, laid out by itself. The + adds a step where it stands; a card's Actions edit, duplicate, move or remove it; Undo takes any of it back. What the rule does is said above in words, and what is still missing below, each a link to its step. The outline holds the same steps and edits as a list, and is the only view on a phone. The kinds of action come from the page">
        <StepsSample />
      </Sample>
    </Stack>
  ),
}
