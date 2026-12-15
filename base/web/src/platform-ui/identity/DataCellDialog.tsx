import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { FormDialog } from '../patterns/FormDialog'
import { useLookup } from '../patterns/useRecord'
import { Segmented } from '../primitives/ChoiceControls'
import { Textarea } from '../primitives/FieldInputs'
import { Cluster, Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { ConditionBuilder } from './ConditionBuilder'
import { IDENTITY_ERRORS, type CellMode, type DataCellRead, type DataRuleOwner, type DataRuleType, type IdentityClient, type RuleNode } from './client'
import { describe, incomplete, toGroup, toNode, type Group } from './dataRules'

/** The cell's starting state in the editor: several stored blocks are shown as one "Any of" (they are ORed). */
function startOf(cell: DataCellRead): { mode: CellMode; root: Group } {
  const live = cell.blocks
  if (live.some((b) => b.mode === 'all')) return { mode: 'all', root: toGroup(null) }
  const conditions = live.filter((b) => b.mode === 'conditions' && b.condition).map((b) => b.condition as RuleNode)
  if (conditions.length === 0) return { mode: 'none', root: toGroup(null) }
  return { mode: 'conditions', root: toGroup(conditions.length === 1 ? conditions[0] : { any: conditions }) }
}

/** A Read cell's editor (P1.2 §1): None / All / Conditions, the condition builder, the summary in words, the live
 *  preview ("As you: N of the M rows you can see") and Save with a reason. The server decides who may (R1, the role's
 *  keys, no rows wider than your own) and says why not. */
export function DataCellDialog({ client, owner, ownerId, ownerLabel, type, cell, onOpenChange }: {
  client: IdentityClient; owner: DataRuleOwner; ownerId: number; ownerLabel: string
  type: DataRuleType; cell: DataCellRead; onOpenChange: (open: boolean) => void
}) {
  const start = startOf(cell)
  const [mode, setMode] = useState<CellMode>(start.mode)
  const [root, setRoot] = useState<Group>(start.root)
  const [reason, setReason] = useState('')
  const condition = mode === 'conditions' ? toNode(root) : null
  const missing = mode === 'conditions' ? (condition === null ? 'Add a condition first.' : incomplete(root)) : null
  const previewKey = missing ? null : ['identity', 'data-preview', owner, ownerId, type.key, mode, JSON.stringify(condition)]
  const preview = useLookup(previewKey, () => client.previewDataCell(owner, ownerId, type.key, mode, condition), { retry: false, errors: 'inline' })
  const noneLabel = owner === 'role' ? 'None' : 'Adds nothing'
  return (
    <FormDialog open onOpenChange={onOpenChange} wide title={`${type.label}: who sees which rows (Read)`}
      description={owner === 'role'
        ? `What ${ownerLabel} gives its holders. Several roles add up: a person sees the rows of any of theirs.`
        : `What ${ownerLabel} adds to the roles it gives its members and the members of the units below it.`}>
      <Stack gap={3}>
        <Segmented aria-label="Which rows" value={mode} onChange={(m) => setMode(m as CellMode)}
          options={[{ value: 'none', label: noneLabel }, { value: 'all', label: 'All' }, { value: 'conditions', label: 'Conditions' }]} />
        {mode === 'conditions' && <ConditionBuilder value={root} onChange={setRoot} fields={type.fields} />}
        <Text size="sm">
          {mode === 'all' ? `Every ${type.label.toLowerCase()}.` : mode === 'none'
            ? (owner === 'role' ? 'No rows: holders see none through this role.' : 'Nothing added.')
            : `Rows where ${describe(condition, type.fields)}.`}
        </Text>
        <Text size="sm" tone="muted" aria-live="polite">
          {missing ?? (preview.data ? `As you: this shows ${preview.data.rows} of the ${preview.data.of} rows you can see.`
            : preview.isError ? 'The preview is not available for this condition.' : 'Counting…')}
        </Text>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium text-neutral-700">Reason (required)</span>
          <Textarea rows={2} value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
        </label>
        <Cluster gap={2} className="justify-end">
          <ActionButton variant="secondary" onAction={() => onOpenChange(false)}>Cancel</ActionButton>
          <ActionButton permission="identity.data_rules.manage" errorMessages={IDENTITY_ERRORS} done="Saved"
            disabled={!!missing || !reason.trim()} disabledReason={missing ?? 'Say why first.'}
            onAction={async () => {
              await client.setDataCell(owner, ownerId, type.key, 'read', { mode, condition, reason: reason.trim() })
              onOpenChange(false)
            }}>Save</ActionButton>
        </Cluster>
      </Stack>
    </FormDialog>
  )
}
