import type { AccessEntity, AccessRead, DataRuleBlock, DataRuleType, ScopeAction } from './client'
import { insideOf, isMove, savedScope, scopeWords, sourceWords, templates } from './accessModel'

/** A read-only scope's detail: the rows in words, and for a person each source that gives them — View's, and Edit's,
 *  Delete's, Export's per source of their key (a source with no rows of the action: its View rows), a transition's per
 *  source of its key (none of its own: the rows of Edit). */
export function RowSources({ e, type, owner, action }: { e: AccessEntity; type: DataRuleType | undefined; owner: AccessRead['owner']; action: ScopeAction }) {
  const sources = action === 'read' ? e.scope?.sources : e.scope?.actions?.[action]?.sources
  if (!sources) {
    return <p className="p-2 text-xs text-neutral-600">Rows: {scopeWords(savedScope(e, action), type, owner, templates(type, undefined, action), insideOf(action))}</p>
  }
  const words = (blocks: DataRuleBlock[]) => action !== 'read' && blocks.length === 0
    ? (isMove(action) ? 'Same as Edit (the rows of Edit)' : 'Same as View (its View rows)')
    : scopeWords(action === 'read' ? savedScope({ ...e, scope: { ...e.scope!, blocks } })
      : savedScope({ ...e, scope: { ...e.scope!, actions: { [action]: { mode: 'conditions' as const, blocks } } } }, action), type, 'role')
  return (
    <ul className="flex flex-col gap-1 p-2 text-xs text-neutral-700">
      {sources.map((s, i) => (
        <li key={i}>
          <span className="font-medium">{sourceWords(s)}</span>
          {s.role_zone && <span> · only from {s.role_zone}{s.counts_here === false ? ' (not from here)' : ''}</span>}
          {': '}
          {s.kind === 'direct' ? (isMove(action) ? words([]) : 'gives no rows') : words(s.blocks)}
        </li>
      ))}
      {sources.length === 0 && <li>No source gives this permission.</li>}
      {action === 'read' && e.scope?.direct_only && <li className="text-warning-700">Given directly only: this gives no rows.</li>}
    </ul>
  )
}
