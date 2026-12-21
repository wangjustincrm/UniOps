import { useMemo } from 'react'
import type { ActionInput, RecordAction } from '../../patterns/recordActions'
import { useListMeta, type ListMeta, type WorkflowMeta, type WorkflowTransition } from '../../resource/listMeta'

/** The reason a transition asks for, as the confirm step's form. */
export const reasonInput = (t: WorkflowTransition): ActionInput | undefined => t.reason === 'none' ? undefined
  : { reason: { label: t.reason === 'required' ? 'Reason (required)' : 'Reason (optional)', optional: t.reason === 'optional' } }

/** A workflow's steps as actions on selected records: each shows with how many of the selection stand where it starts,
 *  and not at all when none does. Only a hint: the confirm step asks the server, which leaves out, with why, those the
 *  person may not take it on; only the others are then sent. */
export function stepActions<T extends { id: number; version: number }>(workflow: WorkflowMeta): RecordAction<T>[] {
  const labelOf = (key: string) => workflow.states.find((s) => s.key === key)?.label ?? key
  return workflow.transitions.filter((t) => !t.system).map((t) => {
    const to = labelOf(t.to), count = (n: number) => `${n} ${n === 1 ? t.parts.one : t.parts.many}`
    return {
      id: t.id, label: t.label, permission: t.key ?? '', scope: 'group', placement: ['bulk'], whenNotFit: 'hidden', onlyFitting: true,
      eligible: (row) => {
        const state = String((row as Record<string, unknown>)[workflow.field])
        return t.from.includes(state) || `Not while it is ${labelOf(state)}.`
      },
      input: reasonInput(t), description: t.confirm ?? undefined,
      title: (n) => `${t.label}: ${count(n)}`,
      will: (n) => `${count(n)} will be ${to}.`,
      done: (n) => (n ? `${t.label}: ${count(n)} now ${to}` : `${t.label}: nothing changed`),
    }
  })
}

/** The steps of this list's workflow (from its /meta), for ListPage's or CrudPage's `actions`; none until it is read. */
export function useStepActions<T extends { id: number; version: number }>(resource: { basePath: string; meta: () => Promise<ListMeta> }): RecordAction<T>[] {
  const workflow = useListMeta(resource).data?.capabilities?.workflow
  return useMemo(() => (workflow ? stepActions<T>(workflow) : []), [workflow])
}
