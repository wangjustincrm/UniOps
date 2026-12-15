import { useEffect, useState } from 'react'
import { useLookup } from '../patterns/useRecord'
import { Segmented } from '../primitives/ChoiceControls'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { ConditionBuilder } from './ConditionBuilder'
import type { AccessEntity, DataRuleOwner, DataRuleType, IdentityClient, ScopeAction, ScopeMode } from './client'
import { ACTION_VERB, VERB_LABEL, sameScope, templates, yoursOf, type ScopeState } from './accessModel'
import { describe, incomplete, toGroup, toNode, type Group } from './dataRules'

/** What the panel holds now, for whoever closes it: `value` null while the condition is unfinished. */
export interface PanelState { value: ScopeState | null; dirty: boolean }

const AS_YOU = 'as-you'

/** The side panel's detail of one rows cell (role-management-ux.md §3, option C): View's None / All / Conditions, or
 *  Edit's, Delete's, Export's Same as View / None / Conditions (p1-2-data-rules.md §3.3: each narrows View), the
 *  templates, the condition builder, the rows in words and the preview — for a holder of the role (or a member of the
 *  unit), chosen in a picker, since "Me" and "My units" mean each holder; or as you. Apply puts it in the unsaved
 *  changes; closing never loses it (the screen keeps it or asks: `onState`). Nothing is saved here. */
export function ScopePanel({ client, owner, ownerId, entity, type, action = 'read', value, onApply, onClose, onState }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; entity: AccessEntity; type: DataRuleType | undefined
  action?: ScopeAction
  value: ScopeState; onApply: (s: ScopeState) => void; onClose: () => void; onState: (s: PanelState) => void
}) {
  const [mode, setMode] = useState<ScopeMode>(value.mode)
  const [root, setRoot] = useState<Group>(toGroup(value.mode === 'conditions' ? value.condition : null))
  const holders = useLookup(['identity', 'holders', owner, ownerId], () => client.holders(owner, ownerId), { retry: false, errors: 'inline' })
  const [forWho, setForWho] = useState<string | null>(null)
  const people = holders.data ?? []
  const who = forWho ?? (people[0] ? String(people[0].id) : AS_YOU)
  const forUser = who === AS_YOU ? null : Number(who)
  const fields = type?.fields ?? []
  const condition = mode === 'conditions' ? toNode(root) : null
  const missing = mode === 'conditions' ? (condition === null ? 'Add a condition first.' : incomplete(root)) : null
  const current: ScopeState | null = missing ? null : { mode, condition: mode === 'conditions' ? condition : null }
  const dirty = current === null || !sameScope(current, value)
  useEffect(() => { onState({ value: current, dirty }) })
  const read = action === 'read'
  const verb = VERB_LABEL[ACTION_VERB[action]]
  // View counts any mode; another action only its conditions (the rows of View that also match them)
  const counted = !missing && (read || mode === 'conditions') && mode !== 'same'
  const key = counted ? ['identity', 'data-preview', owner, ownerId, entity.record_type, mode, JSON.stringify(condition), forUser] : null
  const preview = useLookup(key, () => client.previewDataCell(owner, ownerId, entity.record_type, mode as 'all' | 'conditions' | 'none', condition, forUser),
    { retry: false, errors: 'inline' })
  const ts = templates(type, yoursOf(entity, action), action)
  const noneLabel = owner === 'role' ? 'None' : 'Adds nothing'
  const states = fields.filter((f) => f.role === 'state').map((f) => f.label)
  const holderLabel = (h: (typeof people)[number]) => h.direct ? h.display_name
    : `${h.display_name} (via ${h.via.map((v) => v.member_of ? `${v.org_unit_name}, in ${v.member_of}` : v.org_unit_name).join('; ')})`
  return (
    <Stack gap={3}>
      {read ? (
        <Text size="sm" tone="muted">Which {entity.label} rows this {owner === 'role' ? 'role gives its holders' : 'unit adds for its members'} to
          View.</Text>
      ) : (
        <Text size="sm" tone="muted">Which of the rows {owner === 'role' ? 'it gives' : 'it adds'} to View its {owner === 'role' ? 'holders' : 'members'} may
          {' '}{action === 'write' ? 'edit (and create)' : action === 'delete' ? 'delete or deactivate' : 'export'}: never more than View.
          {action !== 'export' && states.length > 0 && ` ${states.join(', ')}: judged by the row as it stands before the change.`}</Text>
      )}
      <Segmented aria-label="Which rows" value={mode} onChange={(m) => setMode(m as ScopeMode)}
        options={read
          ? [{ value: 'none', label: noneLabel }, { value: 'all', label: 'All' }, { value: 'conditions', label: 'Conditions' }]
          : [{ value: 'same', label: 'Same as View' }, { value: 'none', label: noneLabel }, { value: 'conditions', label: 'Conditions' }]} />
      {ts.length > 0 && (
        <Cluster gap={1}>
          <Text size="xs" tone="muted">Start from:</Text>
          {ts.map((t) => (
            <Button key={t.value} type="button" size="sm" variant="secondary"
              onClick={() => { setMode('conditions'); setRoot(toGroup(t.condition)) }}>{t.label}</Button>
          ))}
        </Cluster>
      )}
      {mode === 'conditions' && <ConditionBuilder value={root} onChange={setRoot} fields={fields} />}
      <Text size="sm">
        {mode === 'all' ? `Every ${entity.label} row.` : mode === 'same' ? `${verb}: the rows of View.`
          : mode === 'none' ? (owner === 'role' ? 'No rows.' : 'Nothing added.')
          : condition === null ? 'No condition yet.' : `${read ? 'Rows' : 'Rows of View'} where ${describe(condition, fields)}.`}
      </Text>
      {mode === 'conditions' && <Text size="xs" tone="muted">“Me” and “My units” mean each holder in turn, not you.</Text>}
      {counted && <Cluster gap={2}>
        <Text size="sm">Preview for</Text>
        <Select aria-label="Preview for" value={who} className="w-64" onChange={(v) => setForWho(v ?? AS_YOU)}
          options={[...people.map((h) => ({ value: String(h.id), label: holderLabel(h) })), { value: AS_YOU, label: 'You (as you see them)' }]} />
      </Cluster>}
      {(counted || missing) && <Text size="sm" tone="muted">
        {missing ?? (preview.data
          ? `${preview.data.for ? `For ${preview.data.for}` : 'As you'}: ${read ? 'this shows' : 'the condition matches'} ${preview.data.rows} of the ${preview.data.of} rows you can see.`
          : preview.isError ? 'The preview is not available for this condition or person.' : 'Counting…')}
        {people.length === 0 && holders.isSuccess && ` Nobody ${owner === 'role' ? 'holds this role' : 'is in this unit'} yet.`}
      </Text>}
      <Cluster gap={2} justify="end">
        <Button type="button" variant="secondary" size="sm" onClick={onClose}>Close</Button>
        <Button type="button" size="sm" disabled={!current} title={missing ?? undefined}
          onClick={() => current && onApply(current)}>Apply</Button>
      </Cluster>
    </Stack>
  )
}
