import { useEffect } from 'react'
import { Chip } from '../primitives/Chip'
import { pathText, treeClientOf } from '../resource/treeClient'
import type { FieldMeta } from '../resource/listMeta'
import { TreePicker } from './TreePicker'
import type { Draft } from './searchDraft'

/** The nodes a field's `under` search names (a tree field's values): each as a chip with its name, and "Add…" to
 *  choose another from its tree. Names missing (a view saved before, a node renamed since) are read again by id. */
export function TreeValues({ field, draft, set }: { field: FieldMeta; draft: Draft; set: (p: Partial<Draft>) => void }) {
  const client = treeClientOf(field.tree)
  const ids = draft.values
  const names = draft.names ?? []
  const missing = ids.some((_, i) => !names[i])
  useEffect(() => {
    if (!client || !missing || ids.length === 0) return
    void client.paths(ids.map(Number)).then((paths) => {
      set({ names: ids.map((id, i) => { const p = paths[id]; return (p && p.length ? p[p.length - 1].name : null) ?? names[i] ?? `#${id}` }) })
    }, () => set({ names: ids.map((id, i) => names[i] ?? `#${id}`) }))  // unreadable: what is known, else the id
  }, [client, missing, ids.join(',')])  // eslint-disable-line react-hooks/exhaustive-deps -- by the ids
  if (!client) return <span className="text-xs text-neutral-500">This tree cannot be searched here.</span>
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {ids.map((id, i) => (
        <Chip key={id} removeLabel={`Remove ${names[i] ?? `#${id}`}`}
          onRemove={() => set({ values: ids.filter((_, j) => j !== i), names: names.filter((_, j) => j !== i) })}>
          {names[i] ?? `#${id}`}
        </Chip>
      ))}
      <TreePicker client={client} label={`Choose a ${field.label.toLowerCase()}`}
        onPick={(n) => { if (!ids.includes(String(n.id))) set({ values: [...ids, String(n.id)], names: [...names, n.name ?? pathText(n.path)] }) }}
        trigger={<button type="button" className="rounded border border-dashed border-neutral-300 px-2 py-0.5 text-xs text-primary-700 hover:bg-primary-50">Add…</button>} />
    </div>
  )
}
