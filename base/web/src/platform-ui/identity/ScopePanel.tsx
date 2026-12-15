import { useEffect, useState } from 'react'
import { useLookup } from '../patterns/useRecord'
import { Segmented } from '../primitives/ChoiceControls'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { ConditionBuilder } from './ConditionBuilder'
import type { AccessEntity, CellMode, DataRuleOwner, DataRuleType, IdentityClient } from './client'
import { sameScope, templates, type ScopeState } from './accessModel'
import { describe, incomplete, toGroup, toNode, type Group } from './dataRules'

/** What the panel holds now, for whoever closes it: `value` null while the condition is unfinished. */
export interface PanelState { value: ScopeState | null; dirty: boolean }

const AS_YOU = 'as-you'

/** The side panel's detail of one View cell (role-management-ux.md §3, option C): None / All / Conditions, the
 *  templates, the condition builder, the rows in words and the preview — for a holder of the role (or a member of the
 *  unit), chosen in a picker, since "Me" and "My units" mean each holder; or as you. Apply puts it in the unsaved
 *  changes; closing never loses it (the screen keeps it or asks: `onState`). Nothing is saved here. */
export function ScopePanel({ client, owner, ownerId, entity, type, value, onApply, onClose, onState }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; entity: AccessEntity; type: DataRuleType | undefined
  value: ScopeState; onApply: (s: ScopeState) => void; onClose: () => void; onState: (s: PanelState) => void
}) {
  const [mode, setMode] = useState<CellMode>(value.mode)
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
  const key = missing ? null : ['identity', 'data-preview', owner, ownerId, entity.record_type, mode, JSON.stringify(condition), forUser]
  const preview = useLookup(key, () => client.previewDataCell(owner, ownerId, entity.record_type, mode, condition, forUser),
    { retry: false, errors: 'inline' })
  const ts = templates(type, entity.scope?.yours)
  const noneLabel = owner === 'role' ? 'None' : 'Adds nothing'
  const holderLabel = (h: (typeof people)[number]) => h.direct ? h.display_name
    : `${h.display_name} (via ${h.via.map((v) => v.member_of ? `${v.org_unit_name}, in ${v.member_of}` : v.org_unit_name).join('; ')})`
  return (
    <Stack gap={3}>
      <Text size="sm" tone="muted">Which {entity.label} rows this {owner === 'role' ? 'role gives its holders' : 'unit adds for its members'} to
        View. Edit, Delete and Export: Same as View, for now.</Text>
      <Segmented aria-label="Which rows" value={mode} onChange={(m) => setMode(m as CellMode)}
        options={[{ value: 'none', label: noneLabel }, { value: 'all', label: 'All' }, { value: 'conditions', label: 'Conditions' }]} />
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
        {mode === 'all' ? `Every ${entity.label} row.` : mode === 'none' ? (owner === 'role' ? 'No rows.' : 'Nothing added.')
          : condition === null ? 'No condition yet.' : `Rows where ${describe(condition, fields)}.`}
      </Text>
      {mode === 'conditions' && <Text size="xs" tone="muted">“Me” and “My units” mean each holder in turn, not you.</Text>}
      <Cluster gap={2}>
        <Text size="sm">Preview for</Text>
        <Select aria-label="Preview for" value={who} className="w-64" onChange={(v) => setForWho(v ?? AS_YOU)}
          options={[...people.map((h) => ({ value: String(h.id), label: holderLabel(h) })), { value: AS_YOU, label: 'You (as you see them)' }]} />
      </Cluster>
      <Text size="sm" tone="muted">
        {missing ?? (preview.data
          ? `${preview.data.for ? `For ${preview.data.for}` : 'As you'}: this shows ${preview.data.rows} of the ${preview.data.of} rows you can see.`
          : preview.isError ? 'The preview is not available for this condition or person.' : 'Counting…')}
        {people.length === 0 && holders.isSuccess && ` Nobody ${owner === 'role' ? 'holds this role' : 'is in this unit'} yet.`}
      </Text>
      <Cluster gap={2} justify="end">
        <Button type="button" variant="secondary" size="sm" onClick={onClose}>Close</Button>
        <Button type="button" size="sm" disabled={!current} title={missing ?? undefined}
          onClick={() => current && onApply(current)}>Apply</Button>
      </Cluster>
    </Stack>
  )
}
