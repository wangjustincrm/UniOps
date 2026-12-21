import { useState } from 'react'
import type { RuleFieldInfo, RuleNode } from '../../identity/client'
import { incomplete, toGroup, toNode } from '../../identity/dataRules'
import { Sheet } from '../../primitives/Sheet'
import { Button } from '../../primitives/shell'
import { useReportUnsaved } from '../../primitives/unsaved'
import { CriteriaEditor } from '../CriteriaEditor'
import type { ActionNode, CheckNode } from './stepModel'
import type { StepActionKind } from './stepWords'

const Unsaved = ({ dirty }: { dirty: boolean }) => { useReportUnsaved(dirty); return null }

/** "Edit criteria": a check's criteria in the one criteria editor. Kept only by Save criteria. */
export function CheckPanel({ check, fields, onClose, onSave }: {
  check: CheckNode; fields: RuleFieldInfo[]; onClose: () => void; onSave: (criteria: RuleNode) => void
}) {
  const [draft, setDraft] = useState(() => toGroup(check.criteria))
  const problem = incomplete(draft)
  const dirty = JSON.stringify(toNode(draft) ?? { all: [] }) !== JSON.stringify(check.criteria)
  return (
    <Sheet open onOpenChange={(o) => { if (!o) onClose() }} title="Edit criteria" description="Which records take the Then steps; the others take Otherwise." size="lg"
      footer={<Button type="button" disabled={!!problem} onClick={() => { const n = toNode(draft); if (n && !problem) onSave(n) }}>Save criteria</Button>}>
      <Unsaved dirty={dirty} />
      <CriteriaEditor value={draft} onChange={setDraft} fields={fields} maxDepth={1} showProblem={draft.items.length > 0} />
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
