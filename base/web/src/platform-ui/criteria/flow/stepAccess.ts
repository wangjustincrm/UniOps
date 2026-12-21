import type { AccessEntity, AccessKeyCell, AccessRead, AccessSource, ScopeAction } from '../../identity/client'
import { isMove } from '../../identity/accessModel'
import type { WorkflowMeta, WorkflowTransition } from '../../resource/listMeta'

/** One step for one person, from their access as the server reads it (AccessRead of a user): may they take it at all,
 *  through what, or why not. Which records is read beside it, per source (RowSources). */
export interface PersonStep { t: WorkflowTransition; may: boolean; through: AccessSource[]; why: string | null }

/** Where the person holds a key: itself, or a broader one that includes it. */
function sourcesOf(read: AccessRead, key: string): { label: string; sources: AccessSource[] } {
  const cells = new Map<string, AccessKeyCell>()
  for (const m of read.modules) {
    for (const c of [...m.more, ...m.entities.flatMap((e) => Object.values(e.cells))]) if (c) cells.set(c.key, c)
  }
  const own = cells.get(key)
  const given = [own, ...(own?.included_in ?? []).map((b) => cells.get(b.key))].filter((c): c is AccessKeyCell => !!c?.given)
  return { label: own?.key_label ?? key, sources: given.flatMap((c) => c.sources ?? []) }
}

/** Whether every source of this action gives no rows at all: a key given directly has none of its own, nor has a source
 *  whose rows are None; one with no rows set for Edit or a step has those of View or Edit. */
function givesNoRows(e: AccessEntity, action: ScopeAction): boolean {
  const sources = (action === 'read' ? e.scope?.sources : e.scope?.actions?.[action]?.sources) ?? []
  return sources.every((s) => (s.kind === 'direct' ? !isMove(action)
    : s.blocks.length ? s.blocks.every((b) => b.mode === 'none') : action === 'read'))
}

/** Whether some rows are set at all for this action: else the step goes with the rows of Edit, and Edit with View's. */
export const hasRows = (e: AccessEntity, action: ScopeAction): boolean =>
  ((action === 'read' ? e.scope?.sources : e.scope?.actions?.[action]?.sources) ?? []).some((s) => s.blocks.some((b) => action !== 'read' || b.mode !== 'all'))

/** The steps a person may take, each with why not. A step needs its own key and, as every change does, those to see and
 *  to edit the record: the first one missing is the reason. */
export function personSteps(read: AccessRead, workflow: WorkflowMeta, recordType: string): PersonStep[] {
  const entity = read.modules.flatMap((m) => m.entities).find((e) => e.record_type === recordType)
  const { view, edit } = entity?.cells ?? {}
  return workflow.transitions.filter((t) => !t.system && t.key).map((t) => {
    const own = sourcesOf(read, t.key!)
    const missing = [t.key!, view?.key, edit?.key].filter((k): k is string => !!k).map((k) => sourcesOf(read, k)).find((k) => !k.sources.length)
    const none = missing || !entity?.scope ? undefined
      : (['read', 'write', ...(t.condition ? [`move:${workflow.name}.${t.id}` as const] : [])] as ScopeAction[]).find((a) => givesNoRows(entity, a))
    const why = !read.owner_active ? 'their account is turned off' : missing ? `they do not hold the permission “${missing.label}”` : none ? `nothing they hold gives them ${t.parts.many} to ${none === 'read' ? 'see' : none === 'write' ? 'edit' : t.parts.verb}` : null
    return { t, may: why === null, through: own.sources, why }
  })
}
