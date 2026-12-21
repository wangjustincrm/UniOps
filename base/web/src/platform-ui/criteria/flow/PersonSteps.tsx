import { Check, X } from 'lucide-react'
import { useState } from 'react'
import type { IdentityClient, MoveAction } from '../../identity/client'
import { sourceWords } from '../../identity/accessModel'
import { RowSources } from '../../identity/RowSources'
import { useCan } from '../../patterns/permissions'
import { useLookup } from '../../patterns/useRecord'
import { Autocomplete } from '../../primitives/Autocomplete'
import type { ComboOption } from '../../primitives/Combobox'
import { Hint, Text } from '../../primitives/Text'
import type { QuerySpec } from '../../resource/querySpec'
import type { WorkflowMeta } from '../../resource/listMeta'
import { RuleSentence } from '../RuleSentence'
import { hasRows, personSteps } from './stepAccess'

const SHOWN = 50
const people = (search: string): QuerySpec => ({ page: 1, pageSize: SHOWN, search: search || undefined, sort: [{ field: 'display_name' }],
  filters: [{ field: 'active', op: 'eq', value: 'true' }] })

/** "Who can take these steps?" (components.md §4, r3): choose a person, read which steps they may take, through which
 *  role and on which records, or why not. From the person's Access tab's own read; whoever may not see people (that
 *  read's key) does not get the question. One record's answer is "Who can see this?" on that record. */
export function PersonSteps({ client, workflow, recordType }: { client: IdentityClient; workflow: WorkflowMeta; recordType: string }) {
  const can = useCan('identity.users.read')
  const [chosen, setChosen] = useState<ComboOption | null>(null)
  const [more, setMore] = useState(false)   // the opened list holds only the first of them
  const person = chosen?.value ?? null
  const find = async (typed: string): Promise<ComboOption[]> => {
    const page = await client.users.list(people(typed))
    if (!typed) setMore(page.total > page.items.length)
    return page.items.map((p) => ({ value: String(p.id), label: p.display_name, hint: p.login }))
  }
  const read = useLookup(can && person ? ['identity', 'access', 'user', Number(person)] : null, () => client.access('user', Number(person)))
  const types = useLookup(can && person ? ['identity', 'data-rule-types'] : null, client.dataRuleTypes, { retry: false, errors: 'inline' })
  if (!can) return null
  const steps = read.data ? personSteps(read.data, workflow, recordType) : []
  const many = steps[0]?.t.parts.many ?? 'records'
  const entity = read.data?.modules.flatMap((m) => m.entities).find((e) => e.record_type === recordType)
  const type = types.data?.find((t) => t.key === recordType)
  const name = read.data?.owner_label ?? ''
  const rows = (action: 'read' | 'write' | MoveAction) => entity?.scope && <RowSources e={entity} type={type} owner="user" action={action} />
  return (
    <section aria-label="Who can take these steps?" className="flex flex-col gap-2 rounded-md border border-neutral-200 bg-white p-3" data-person-steps>
      <h3 className="text-sm font-semibold text-neutral-900">Who can take these steps?</h3>
      <div className="w-72 max-w-full">
        <Autocomplete aria-label="Person" value={person} selectedLabel={chosen?.label} placeholder="Choose a person…" emptyText="Nobody by that name"
          loadOptions={find} onChange={(v, o) => setChosen(v === null ? null : o ?? { value: v, label: v })} />
      </div>
      {more && <Hint as="p">Showing the first {SHOWN}: type to find others.</Hint>}
      <div role="status" aria-label="Their steps" className="flex flex-col gap-2">
        {person && read.isPending && <Hint as="p">Reading…</Hint>}
        {read.isError && <Hint as="p">Their access could not be read.</Hint>}
        {read.data && (
          <>
            <ul className="divide-y divide-neutral-100">
              {steps.map(({ t, may, why, through }) => (
                <li key={t.id} className="flex gap-2 py-2 text-sm" data-step-of={t.id} data-may={may}>
                  {may ? <Check className="mt-0.5 h-4 w-4 shrink-0 text-success-700" aria-hidden /> : <X className="mt-0.5 h-4 w-4 shrink-0 text-danger-700" aria-hidden />}
                  <div className="min-w-0 break-words">
                    {may ? <RuleSentence parts={{ ...t.parts, who: [name], criteria: null }} />
                      : <Text size="sm">{name} cannot {t.parts.verb} {t.parts.many}: {why}.</Text>}
                    {may && <Text size="xs" tone="muted" className="block">Through {through.map((s) => sourceWords(s) + (s.role_zone ? ` (only from ${s.role_zone})` : '')).join(', ')}.</Text>}
                    {may && t.condition && entity?.scope && hasRows(entity, `move:${workflow.name}.${t.id}`) && <><Text size="xs" tone="muted" className="block">Of the {t.parts.many} below, only:</Text>{rows(`move:${workflow.name}.${t.id}`)}</>}
                  </div>
                </li>
              ))}
            </ul>
            {steps.some((s) => s.may) && (entity?.scope && (hasRows(entity, 'read') || hasRows(entity, 'write')) ? (
              <div className="text-sm">
                <p className="font-medium text-neutral-900">Which {many}? Those {name} may both see and edit.</p>
                <p className="mt-1 text-xs text-neutral-600">See:</p>{rows('read')}
                <p className="text-xs text-neutral-600">Edit:</p>{rows('write')}
              </div>
            ) : <Hint as="p">{read.data.scopes_shown ? `On every one of the ${many}.` : `Which ${many} is part of data access, which you may not see.`}</Hint>)}
            <Hint as="p">A record can still refuse a step for a reason of its own; its page then says why.</Hint>
          </>
        )}
      </div>
    </section>
  )
}
