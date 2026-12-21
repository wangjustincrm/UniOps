import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { FormDialog } from '../patterns/FormDialog'
import { useLookup } from '../patterns/useRecord'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Text } from '../primitives/Text'
import type { QuerySpec } from '../resource/querySpec'
import { IDENTITY_ERRORS, type DataExplanation, type IdentityClient, type ScopeAction } from './client'
import { isMove } from './accessModel'

const ACTIVE_PEOPLE: QuerySpec = { page: 1, pageSize: 200, sort: [{ field: 'display_name' }], filters: [{ field: 'active', op: 'eq', value: 'true' }] }
const LEVEL_WORDS: Record<string, string> = { hidden: 'Hidden', masked: 'Masked', read_only: 'Read-only', editable: 'Editable' }
/** "Connects from": outside every network zone (an empty list of zones). */
const OUTSIDE = '__outside'
const ACTIONS: { value: ScopeAction; label: string }[] = [
  { value: 'read', label: 'see' }, { value: 'write', label: 'edit' }, { value: 'delete', label: 'delete' }, { value: 'export', label: 'export' },
]

/** "Why can't X see this?" (P1.2 §10): pick a person (and the action), and the server says, per source of the
 *  permission, its rows and the first part that is false with the values it compared. Asked of a record you see,
 *  about a person whose permissions you all hold (identity.users.read + identity.data_rules.read); its refusals are
 *  said in the dialog. Judged from your connection's network, said as the person's. */
export function ExplainDialog({ client, recordType, recordId, recordName, fields, onOpenChange }: {
  client: IdentityClient
  recordType: string
  recordId: number
  /** The record in the title (a contact's name). */
  recordName?: string
  /** The record type's access fields (P1.4): offered as "which field?", so it says why the person sees that field
   *  as they do (hidden, masked…) and from which roles. Left out: the row question only. */
  fields?: { name: string; label: string }[]
  onOpenChange: (open: boolean) => void
}) {
  const people = useLookup(['identity', 'users', 'active'], () => client.users.list(ACTIVE_PEOPLE))
  const [person, setPerson] = useState<string | null>(null)
  const [action, setAction] = useState<string | null>('read')
  const [field, setField] = useState<string | null>(null)
  const [answer, setAnswer] = useState<DataExplanation | null>(null)
  // UX round 4 M6: where the person connects from; none chosen = your network now
  const zones = useLookup(['identity', 'network'], () => client.network()).data?.zones ?? []
  const [from, setFrom] = useState<string | null>(null)
  // a transition with criteria of its own is an action to ask about too, in its own words
  const types = useLookup(['identity', 'data-rule-types'], client.dataRuleTypes, { retry: false, errors: 'inline' }).data
  const moves = types?.find((t) => t.key === recordType)?.actions.filter((a) => isMove(a.action)) ?? []
  const ask = async (f: string | null) => setAnswer(await client.explainDataRule(Number(person), recordType, recordId,
    (action ?? 'read') as ScopeAction, field, f === null ? null : f === OUTSIDE ? [] : [f]))
  return (
    <FormDialog open onOpenChange={onOpenChange} title={`Who can see ${recordName ?? 'this record'}?`}
      description="Choose a person and an action to see whether they can, and why.">
      <Stack gap={3}>
        <Cluster gap={2}>
          <Select aria-label="Person" value={person} placeholder="Choose a person…" className="w-56"
            options={(people.data?.items ?? []).map((p) => ({ value: String(p.id), label: p.display_name }))}
            onChange={(v) => { setPerson(v); setAnswer(null) }} />
          <Select aria-label="Connects from" value={from} emptyLabel="Your network now" className="w-44"
            options={[...zones.map((z) => ({ value: z, label: `The ${z}` })), { value: OUTSIDE, label: 'Outside every zone' }]}
            onChange={(v) => { setFrom(v); if (answer && person !== null) void ask(v).catch(() => setAnswer(null)) }} />
          <Select aria-label="Action" value={action} className="w-32"
            options={[...ACTIONS, ...moves.map((a) => ({ value: a.action, label: a.verb ?? a.label ?? a.action }))]}
            onChange={(v) => { setAction(v); setAnswer(null) }} />
          {fields && fields.length > 0 && (
            <Select aria-label="Field" value={field} emptyLabel="Whole record" className="w-40"
              options={fields.map((f) => ({ value: f.name, label: f.label }))}
              onChange={(v) => { setField(v); setAnswer(null) }} />
          )}
          <ActionButton permission="identity.data_rules.read" errorMessages={IDENTITY_ERRORS} refreshes={false}
            disabled={person === null} disabledReason="Choose a person first."
            onAction={() => ask(from)}>
            Explain
          </ActionButton>
        </Cluster>
        {answer && <Explanation answer={answer} />}
      </Stack>
    </FormDialog>
  )
}

/** The server's answer in words: the summary, then each source with its blocks (✓ gives it, ✗ and why not). */
export function Explanation({ answer }: { answer: DataExplanation }) {
  return (
    <Stack gap={2} role="status" aria-label="Explanation">
      <Text weight="medium" tone={answer.sees ? 'success' : 'warning'}>{answer.summary}</Text>
      {answer.sources.length > 0 && (
        <ul className="flex flex-col gap-1.5 text-sm text-neutral-700">
          {answer.sources.map((s, i) => (
            <li key={i}>
              <span className="font-medium">{s.name}</span>{s.admits ? ': gives it' : s.why ? `: ${s.why}` : ''}
              {s.blocks.length > 0 && (
                <ul className="ml-4 list-disc text-xs text-neutral-600">
                  {s.blocks.map((b, j) => (
                    <li key={j}>{b.cell === 'view' ? 'View' : `${b.cell[0].toUpperCase()}${b.cell.slice(1)}`} rows{b.label ? ` “${b.label}”` : ''}: {b.admits ? 'include it' : b.why ?? 'do not include it'}</li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
      {answer.field && (
        <Stack gap={1} aria-label={`Field ${answer.field.label}`}>
          <Text weight="medium">{answer.field.summary}</Text>
          <ul className="flex flex-col gap-1 text-sm text-neutral-700">
            {answer.field.sources.map((s, i) => (
              <li key={i}>
                <span className="font-medium">{s.name}</span> ({s.key === 'read' ? 'View' : 'Edit'} key): {s.words ?? LEVEL_WORDS[s.level] ?? s.level}
                {s.counts_here ? '' : `, not from here (only from ${s.role_zone ?? 'its zone'})`}
              </li>
            ))}
          </ul>
        </Stack>
      )}
      {/* UX round 3 M6: judged from the asker's network, said as the person's */}
      <Text size="xs" tone="muted">
        This is the answer if {answer.person} connects from {answer.network.length ? `the ${answer.network.join(' or the ')}` : 'outside every network zone'}
        {!answer.network_here || answer.network_here.join() === answer.network.join() ? ' (your network now)' : ''}.
      </Text>
    </Stack>
  )
}
