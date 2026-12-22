import { useMemo, useState } from 'react'
import { ErrorMessage } from '../../patterns/ErrorMessage'
import { Stack } from '../../primitives/Layout'
import { businessErrorOf } from '../../resource/businessError'
import { useCrudResource } from '../../resource/useCrudResource'
import { StepBuilder, type Refused } from '../flow/StepBuilder'
import { START_ID } from '../flow/stepLayout'
import type { StepNode } from '../flow/stepModel'
import type { StepProblem } from '../flow/stepReview'
import type { NotificationClient, NotificationOptions, NotificationRule } from './client'
import { emailKind, type EmailChoices } from './emailKind'
import { taskKind } from './taskKind'

/** What the server refused, by step: `details.problems` of `notification.steps`. */
function refusedSteps(e: unknown): StepProblem[] {
  const found = businessErrorOf(e)?.details.problems
  return Array.isArray(found) ? found.map((p: { node: string | null; problem: string }) => ({ id: p.node ?? START_ID, text: `${p.problem.slice(0, 1).toUpperCase()}${p.problem.slice(1)}.` })) : []
}

/** A rule's steps in the step builder, saved by its own button. */
export function RuleSteps({ rule, client, options, choices, readOnly, errorMessages }: {
  rule: NotificationRule; client: NotificationClient; options: NotificationOptions | undefined; choices: EmailChoices; readOnly: boolean; errorMessages: Record<string, string>
}) {
  const { update } = useCrudResource(client.rules)
  // What the edit started from. Someone else's change comes in only while nothing here is unsaved; over an unsaved
  // edit it is left for the save, which the server refuses with the older version.
  const [from, setFrom] = useState({ steps: rule.steps, version: rule.version })
  const [now, setNow] = useState<StepNode | null>(rule.steps)
  const [kept, setKept] = useState<StepNode | null>(rule.steps)
  const [error, setError] = useState<unknown>(null)
  if (rule.version > from.version && (now === kept || rule.steps === from.steps)) {
    const other = rule.steps !== from.steps
    setFrom({ steps: rule.steps, version: rule.version })
    if (other) { setNow(rule.steps); setKept(rule.steps) }
  }
  const event = options?.events.find((e) => e.key === rule.event)
  const offered = options?.actions.some((a) => a.key === 'task') ?? false
  // "Open a task" only where the application has a task list (the server's options say)
  const actions = useMemo(() => [emailKind(choices), ...(offered ? [taskKind(choices)] : [])], [choices, offered])
  const save = async (steps: StepNode | null): Promise<void | Refused> => {
    setError(null)
    try {
      const saved = await update.mutateAsync({ id: rule.id, data: { steps }, version: from.version })
      setFrom((f) => ({ ...f, version: saved.version }))  // the steps stay the object they are: undo goes on
      setKept(steps)
      return undefined
    } catch (e) {
      const refused = refusedSteps(e)
      if (!refused.length) setError(e)
      return { refused }
    }
  }
  return (
    <Stack gap={3}>
      <StepBuilder key={rule.id} value={from.steps} onChange={setNow} onSave={readOnly ? undefined : save} readOnly={readOnly} actions={actions}
        start={{ title: event ? `When ${event.happens}` : `When ${rule.event_label}` }} fields={event?.fields.length ? event.fields : rule.fields} />
      <ErrorMessage error={error} messages={errorMessages} />
    </Stack>
  )
}
