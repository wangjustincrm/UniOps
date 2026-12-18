import { useState } from 'react'
import {
  Checkbox, CriteriaEditor, FlowList, FlowView, RuleSentence, Stack, Text, describeCriteria, ruleSentence, toGroup, toNode,
  type CriteriaGroup, type FlowItem, type FlowState, type FlowTransition, type RuleFieldInfo, type RuleParts,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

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
      <FlowView states={ORDER_STATES} transitions={ORDER_MOVES} current="submitted" onSelect={setChosen} label="Order workflow" height={460} />
      <Text size="sm" data-flow-chosen>
        {move ? `${move.label}: ${move.sentence}` : state ? `${state.label}: ${ORDER_MOVES.filter((t) => t.from.includes(state.key)).length} ways out.`
          : 'Choose a box, an arrow or a line of the list.'}
      </Text>
    </Stack>
  )
}

export const rules: GallerySection = {
  id: 'rules',
  title: 'Rules and workflow',
  intro: 'The one editor for criteria: data access, notification rules and workflow transitions all use it. Lines '
    + 'combine with All of / Any of / None of, each value is picked by the field\'s kind, and a short note under each '
    + 'choice says what it means. A record type\'s fields come from the server, never written in a page.',
  shows: ['CriteriaEditor', 'RuleSentence', 'FlowView', 'FlowList'],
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
    </Stack>
  ),
}
