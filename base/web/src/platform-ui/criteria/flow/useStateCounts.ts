import { useOpenView } from '../../patterns/openRecord'
import { useRecordList } from '../../patterns/useRecord'
import type { WorkflowMeta } from '../../resource/listMeta'
import type { Page, QuerySpec } from '../../resource/querySpec'
import { resourceKey } from '../../resource/viewsApi'
import type { FlowState } from './flowModel'

export interface RecordsOf {
  client: { basePath: string; list: (spec: QuerySpec) => Promise<Page<unknown>> }
  /** The app's page with that list ("/contacts"). */
  page: string
}

/** How many records stand in each state, each a way to the list filtered on it: one read of the list, grouped by the
 *  workflow's field, so the numbers are of the records this person may see. Undefined: not read (yet), or the list does
 *  not group by that field: no number is better than a wrong one. `failed`: the read was refused or broke. */
export function useStateCounts(records: RecordsOf | null, workflow: WorkflowMeta):
  { counts?: Record<string, FlowState['count']>; failed: boolean } {
  const openView = useOpenView()
  const q = useRecordList(records?.client ?? { basePath: '', list: async () => ({ items: [], total: 0 }) },
    records ? { page: 1, pageSize: 1, group: [{ field: workflow.field }] } : null, { errors: 'inline', retry: false })
  if (!records || !q.data?.groups || q.data.groups_truncated) return { failed: !!records && q.isError }
  const n = new Map(q.data.groups.map((g) => [String(g.key[0]), g.count]))
  const { one, many } = workflow.transitions[0]?.parts ?? { one: 'record', many: 'records' }
  const counts = Object.fromEntries(workflow.states.map((s) => {
    const c = n.get(s.key) ?? 0
    return [s.key, { words: c === 0 ? `No ${many}` : `${c} ${c === 1 ? one : many}`,
      onOpen: c === 0 ? undefined : () => openView(records.page, resourceKey(records.client.basePath),
        { name: s.label, state: { filters: [{ field: workflow.field, op: 'eq', value: s.key }] } }) }]
  }))
  return { counts, failed: false }
}
