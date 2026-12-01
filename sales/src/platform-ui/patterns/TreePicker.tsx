import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Popover } from '../primitives/Popover'
import { TreeView, type TreeKind } from '../primitives/TreeView'
import { pathText, type FoundNode, type TreeClient, type TreeNode } from '../resource/treeClient'

export interface TreePickerProps {
  client: TreeClient
  /** What opens it (a button). */
  trigger: ReactNode
  /** Its accessible name ("Choose a customer group"). */
  label: string
  onPick: (node: FoundNode) => void
  kinds?: Record<string, TreeKind>
  /** Only nodes of these kinds may be chosen (others are shown, not choosable); absent: any. */
  allowKinds?: string[]
  /** A node that may not be chosen (e.g. the one being moved, and what is under it). */
  refuse?: (node: TreeNode) => string | null
}

/** Choose a node of a tree: by typing part of its name (each hit with its whole path), or by browsing the tree. */
export function TreePicker({ client, trigger, label, onPick, kinds, allowKinds, refuse }: TreePickerProps) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hits, setHits] = useState<FoundNode[]>([])
  const [browse, setBrowse] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const asked = useRef(0)  // only the latest query's answer is shown (an earlier one may come back later)
  useEffect(() => {
    if (!open || browse) return
    const t = window.setTimeout(() => {
      const n = ++asked.current
      void client.search(q).then((h) => { if (n === asked.current) setHits(h) }, () => { if (n === asked.current) setHits([]) })
    }, 250)
    return () => window.clearTimeout(t)
  }, [q, open, browse, client])
  const why = (n: TreeNode) => (allowKinds && n.kind && !allowKinds.includes(n.kind) ? `Not a ${allowKinds.join(' or ')}` : refuse?.(n) ?? null)
  const pick = (n: FoundNode) => { if (why(n) === null) { onPick(n); setOpen(false) } }
  const pickBrowsed = async (n: TreeNode) => {
    if (why(n) !== null) return
    setError(null)
    try {
      const paths = await client.paths([n.id])
      pick({ ...n, path: paths[String(n.id)] ?? [] })
    } catch {
      setError("Couldn't read where it is: try again")
    }
  }
  return (
    <Popover open={open} onOpenChange={(o) => { setOpen(o); setError(null); if (!o) { setQ(''); setBrowse(false) } }} trigger={trigger} className="w-[min(28rem,90vw)]">
      <div role="dialog" aria-label={label} className="flex flex-col gap-2 text-sm">
        <div className="flex items-center gap-2">
          <input aria-label={`${label}: search`} autoFocus value={q} disabled={browse} onChange={(e) => setQ(e.target.value)}
            placeholder="Type part of a name…" className="min-w-0 flex-1 rounded border border-neutral-200 px-2 py-1 disabled:bg-neutral-50" />
          <button type="button" aria-pressed={browse} onClick={() => setBrowse((b) => !b)}
            className="rounded px-2 py-1 text-xs text-primary-700 hover:bg-primary-50">{browse ? 'Search' : 'Browse'}</button>
        </div>
        {error && <p className="text-xs text-danger-700">{error}</p>}
        {browse ? (
          <div className="max-h-80 overflow-auto"><TreeView aria-label={label} load={client.children} kinds={kinds} onSelect={(n) => void pickBrowsed(n)} /></div>
        ) : (
          <ul role="listbox" aria-label={`${label}: results`} className="max-h-80 overflow-auto">
            {hits.length === 0 && <li className="px-2 py-1 text-neutral-500">{q ? 'Nothing found' : 'Type to search'}</li>}
            {hits.map((n) => {
              const no = why(n)
              return (
                <li key={n.id} role="option" aria-selected={false} aria-disabled={no !== null || undefined} title={no ?? undefined}
                  tabIndex={0} onClick={() => pick(n)} onKeyDown={(e) => { if (e.key === 'Enter') pick(n) }}
                  className={no ? 'cursor-not-allowed rounded px-2 py-1 opacity-50' : 'cursor-pointer rounded px-2 py-1 hover:bg-neutral-50'}>
                  <span className="block font-medium text-neutral-800">{n.name}</span>
                  <span className="block truncate text-xs text-neutral-500">{pathText(n.path)}</span>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </Popover>
  )
}
