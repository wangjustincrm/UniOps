import { useState } from 'react'
import type { RuleFieldInfo } from '../../identity/client'
import { Dialog } from '../../primitives/Dialog'
import { RadioList, type RadioChoice } from '../../primitives/RadioList'
import { Button } from '../../primitives/shell'
import { countSteps, type CheckNode } from './stepModel'
import { stepName, type StepActionKind } from './stepWords'

export type Keep = 'then' | 'otherwise' | 'none'
const steps = (n: number) => `${n} step${n === 1 ? '' : 's'}`

/** What removing a check may leave, in words: only one of its branches can take its place. */
export function keepChoices(n: CheckNode): RadioChoice[] {
  const t = countSteps(n.then), o = countSteps(n.otherwise)
  const without = (gone: number, name: string) => (gone ? ` The ${name} steps (${gone}) are removed.` : '')
  return [
    ...(t ? [{ value: 'then', label: `Keep the Then steps (${t})`, note: `They are done for every record that gets here.${without(o, 'Otherwise')}` }] : []),
    ...(o ? [{ value: 'otherwise', label: `Keep the Otherwise steps (${o})`, note: `They are done for every record that gets here.${without(t, 'Then')}` }] : []),
    { value: 'none', label: 'Remove them all', note: `The check and the ${steps(t + o)} under it.` },
  ]
}

/** "Remove this check?": which of its branches stays. Nothing is chosen for the person when both hold steps. */
export function RemoveCheck({ check, fields, kinds, onCancel, onRemove }: {
  check: CheckNode; fields: RuleFieldInfo[]; kinds: StepActionKind[]; onCancel: () => void; onRemove: (keep: Keep) => void
}) {
  const choices = keepChoices(check)
  const [keep, setKeep] = useState<string | null>(choices.length === 2 ? choices[0].value : null)
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onCancel() }} title="Remove this check?" description={stepName(check, fields, kinds)}
      footer={<>
        <Button type="button" variant="secondary" onClick={onCancel}>Cancel</Button>
        <Button type="button" variant="destructive" disabled={!keep} onClick={() => keep && onRemove(keep as Keep)}>Remove check</Button>
      </>}>
      <RadioList label="What happens to the steps under it?" value={keep} onChange={setKeep} options={choices} />
    </Dialog>
  )
}
