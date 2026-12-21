import { useState } from 'react'
import type { RuleFieldInfo, RuleNode } from '../../identity/client'
import { incomplete, toGroup, toNode, type Group } from '../../identity/dataRules'
import { Sheet } from '../../primitives/Sheet'
import { Button } from '../../primitives/shell'
import { useReportUnsaved } from '../../primitives/unsaved'
import { CriteriaEditor } from '../CriteriaEditor'
import { newLine } from '../criteriaLine'
import type { ActionNode, CheckNode } from './stepModel'
import type { StepActionKind } from './stepWords'

const Unsaved = ({ dirty }: { dirty: boolean }) => { useReportUnsaved(dirty); return null }

/** "Edit criteria": a check's criteria in the one criteria editor. Kept only by Save criteria. */
export function CheckPanel({ check, fields, onClose, onSave }: {
  check: CheckNode; fields: RuleFieldInfo[]; onClose: () => void; onSave: (criteria: RuleNode) => void
}) {
  // A check nobody filled in yet opens on its first criteria, not on an empty page.
  const [first] = useState((): Group => {
    const g = toGroup(check.criteria)
    return g.items.length || !fields.length ? g : { ...g, items: [newLine(fields)] }
  })
  const [draft, setDraft] = useState(first)
  const problem = incomplete(draft)
  const save = () => { const n = toNode(draft); if (n && !problem) onSave(n) }
  return (
    <Sheet open onOpenChange={(o) => { if (!o) onClose() }} title="Edit criteria" description="A record that matches takes the Then steps, any other the Otherwise steps." size="md"
      footer={<>
        {problem && <p className="mr-auto self-center text-sm text-neutral-600" role="status">{draft.items.length ? problem : 'Add at least one.'}</p>}
        <Button type="button" variant="secondary" disabled={!fields.length} onClick={() => setDraft((g) => ({ ...g, items: [...g.items, newLine(fields)] }))}>Add criteria</Button>
        <Button type="button" disabled={!!problem} onClick={save}>Save criteria</Button>
      </>}>
      <Unsaved dirty={JSON.stringify(draft) !== JSON.stringify(first)} />
      <CriteriaEditor layout="blocks" hideAdd value={draft} onChange={setDraft} fields={fields} maxDepth={1} />
    </Sheet>
  )
}

/** An action's own editor, as the page gives it. */
export function ActionPanel({ action, kind, onClose, onSave }: {
  action: ActionNode; kind: StepActionKind; onClose: () => void; onSave: (config: Record<string, unknown>) => void
}) {
  const [draft, setDraft] = useState(action.config)
  const problem = kind.problem?.(draft) ?? null
  const Editor = kind.editor
  return (
    <Sheet open onOpenChange={(o) => { if (!o) onClose() }} title={kind.label} description={kind.help} size="md"
      footer={<>
        {problem && <p className="mr-auto self-center text-sm text-warning-800">{problem}</p>}
        <Button type="button" disabled={!!problem} onClick={() => onSave(draft)}>Save</Button>
      </>}>
      <Unsaved dirty={JSON.stringify(draft) !== JSON.stringify(action.config)} />
      <Editor config={draft} onChange={setDraft} />
    </Sheet>
  )
}
