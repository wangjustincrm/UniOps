import { useEffect, useState, type ReactNode } from 'react'
import { PageHeader } from '../primitives/PageHeader'
import { Sheet } from '../primitives/Sheet'
import { TreeView, type TreeKind } from '../primitives/TreeView'
import { useBreakpoint } from '../primitives/useResponsive'
import { pathText, type FoundNode, type TreeClient, type TreeMeta, type TreeNode } from '../resource/treeClient'
import { AddChild, TreeNodePanel } from './TreeNodePanel'

export interface TreePageProps {
  title: string
  client: TreeClient
  /** Each kind's icon and name. */
  kinds: Record<string, TreeKind>
  /** Whoever may change the tree (the tree's write permission). */
  canWrite: boolean
  /** What a node made automatically says, and the list of them is titled with (the module's words). */
  autoCreatedNote?: string
  /** One line under the title: how the tree is used (the module's words). */
  hint?: string
  /** What the module shows of the chosen node, below its own fields (e.g. a unit's members and roles). */
  nodeDetail?: (node: TreeNode) => ReactNode
}

/** A tree as a page: browsed on the left (lazy, keyboard), the chosen node on the right — its path, its name, what may
 *  be added under it, Move to…, Archive — and the nodes made automatically, to review. On a phone the node opens in a
 *  sheet over the tree. Which kind may sit under which, and what names a node, are the server's (its /rules). */
export function TreePage({ title, client, kinds, canWrite, autoCreatedNote = 'Made automatically — to review', hint, nodeDetail }: TreePageProps) {
  const [meta, setMeta] = useState<TreeMeta>()
  const [selected, setSelected] = useState<TreeNode | null>(null)
  const [version, setVersion] = useState(0)
  const [review, setReview] = useState<FoundNode[] | null>(null)
  const narrow = ['base', 'sm'].includes(useBreakpoint())
  const loadRules = () => void client.meta().then(setMeta, () => {})
  useEffect(loadRules, [client])  // per tree
  const REVIEW_MAX = 100
  const loadReview = () => void client.search('', { limit: REVIEW_MAX, autoCreated: true }).then(setReview, () => setReview([]))
  const changed = (node: TreeNode | null) => {
    setSelected(node)
    setVersion((v) => v + 1)
    loadRules()  // what may be chosen moves with the tree (a partner given its account is no longer offered)
    if (review) loadReview()
  }
  const panel = selected && <TreeNodePanel key={`${selected.id}:${selected.version ?? ''}:${version}`} client={client} meta={meta} node={selected} kinds={kinds} canWrite={canWrite} onChanged={changed} autoCreatedNote={autoCreatedNote} detail={nodeDetail?.(selected)} />
  // The kinds that may sit at the top level, but never one a person does not add (reserved): a first node, a new root.
  const topKinds = Object.entries(meta?.kinds ?? {}).filter(([k, under]) => under.includes('') && !meta?.reserved?.includes(k)).map(([k]) => k)
  const [topError, setTopError] = useState<string | null>(null)
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title={title} actions={meta?.reviewable === false ? undefined : (
        <button type="button" aria-pressed={review !== null} onClick={() => (review ? setReview(null) : loadReview())}
          title={review ? undefined : `${autoCreatedNote}: the nodes made automatically, to check and keep or fix`}
          className="rounded border border-neutral-200 px-3 py-1.5 text-sm hover:bg-neutral-50">
          {review ? 'Back to the tree' : 'To review'}
        </button>)} />
      {hint && <p className="-mt-2 text-sm text-neutral-600">{hint}</p>}
      <div className="grid gap-4 md:grid-cols-[minmax(16rem,1fr)_minmax(18rem,1.2fr)]">
        <div className="min-w-0 rounded-lg border border-neutral-200 bg-white p-2">
          {review ? (
            <ul aria-label={autoCreatedNote} className="flex flex-col text-sm">
              {review.length === 0 && <li className="px-2 py-1 text-neutral-500">Nothing to review</li>}
              {review.length >= REVIEW_MAX && <li className="px-2 py-1 text-xs text-neutral-500">Showing the first {REVIEW_MAX}: review these, and the next ones show.</li>}
              {review.map((n) => (
                <li key={n.id}>
                  <button type="button" onClick={() => setSelected(n)} className="w-full rounded px-2 py-1 text-left hover:bg-neutral-50">
                    <span className="block font-medium">{n.name}</span>
                    <span className="block truncate text-xs text-neutral-500">{pathText(n.path)}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <TreeView aria-label={title} load={client.children} kinds={kinds} selected={selected?.id ?? null} version={version}
              onSelect={setSelected}
              badge={(n) => (n.auto_created ? <span className="flex-none rounded bg-warning-50 px-1 text-xs text-warning-800">to review</span> : null)} />
          )}
          {canWrite && !review && topKinds.length > 0 && (
            <div className="mt-2 px-1">
              {topError && <p role="alert" className="text-xs text-danger-700">{topError}</p>}
              <AddChild kinds={topKinds} meta={meta} label={(k) => kinds[k]?.label ?? k} title="Add at the top level"
                onAdd={async (body) => {
                  setTopError(null)
                  try { await client.add({ parent_id: null, ...body }); changed(selected); return true } catch (e) { setTopError(e instanceof Error ? e.message : String(e)); return false }
                }} />
            </div>
          )}
        </div>
        {!narrow && <div className="min-w-0 rounded-lg border border-neutral-200 bg-white p-3">{panel ?? <p className="text-sm text-neutral-500">Choose a node.</p>}</div>}
      </div>
      {narrow && <Sheet open={!!selected} onOpenChange={(o) => { if (!o) setSelected(null) }} title={selected?.name ?? title}>{panel}</Sheet>}
    </div>
  )
}
