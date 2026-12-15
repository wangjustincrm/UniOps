import { useState } from 'react'
import { useLookup } from '../patterns/useRecord'
import { Segmented } from '../primitives/ChoiceControls'
import { Cluster, Stack } from '../primitives/Layout'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { ConditionBuilder } from './ConditionBuilder'
import type { AccessEntity, CellMode, DataRuleOwner, DataRuleType, IdentityClient } from './client'
import { templates, type ScopeState } from './accessModel'
import { describe, incomplete, toGroup, toNode, type Group } from './dataRules'

/** The side panel's detail of one View cell (role-management-ux.md §3, option C): None / All / Conditions, the templates,
 *  the condition builder, the rows in words and the preview ("As you"). Apply puts it in the unsaved changes; nothing is
 *  saved here (the change bar saves everything as one). */
export function ScopePanel({ client, owner, ownerId, entity, type, value, onApply, onCancel }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; entity: AccessEntity; type: DataRuleType | undefined
  value: ScopeState; onApply: (s: ScopeState) => void; onCancel: () => void
}) {
  const [mode, setMode] = useState<CellMode>(value.mode)
  const [root, setRoot] = useState<Group>(toGroup(value.mode === 'conditions' ? value.condition : null))
  const fields = type?.fields ?? []
  const condition = mode === 'conditions' ? toNode(root) : null
  const missing = mode === 'conditions' ? (condition === null ? 'Add a condition first.' : incomplete(root)) : null
  const key = missing ? null : ['identity', 'data-preview', owner, ownerId, entity.record_type, mode, JSON.stringify(condition)]
  const preview = useLookup(key, () => client.previewDataCell(owner, ownerId, entity.record_type, mode, condition), { retry: false, errors: 'inline' })
  const ts = templates(type, entity.scope?.yours)
  const noneLabel = owner === 'role' ? 'None' : 'Adds nothing'
  return (
    <Stack gap={3}>
      <Text size="sm" tone="muted">Which {entity.label.toLowerCase()} rows this {owner === 'role' ? 'role gives its holders' : 'unit adds for its members'} (View).
        Edit, Delete and Export follow View for now.</Text>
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
        {mode === 'all' ? `Every ${entity.label.toLowerCase()}.` : mode === 'none' ? (owner === 'role' ? 'No rows.' : 'Nothing added.')
          : `Rows where ${describe(condition, fields)}.`}
      </Text>
      <Text size="sm" tone="muted">
        {missing ?? (preview.data ? `As you: this shows ${preview.data.rows} of the ${preview.data.of} rows you can see.`
          : preview.isError ? 'The preview is not available for this condition.' : 'Counting…')}
      </Text>
      <Cluster gap={2} justify="end">
        <Button type="button" variant="secondary" size="sm" onClick={onCancel}>Cancel</Button>
        <Button type="button" size="sm" disabled={!!missing} title={missing ?? undefined}
          onClick={() => onApply({ mode, condition: mode === 'conditions' ? condition : null })}>Apply</Button>
      </Cluster>
    </Stack>
  )
}
