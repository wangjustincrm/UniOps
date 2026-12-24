import { ChevronDown, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { cn } from '../lib/cn'

export interface TreeKind { icon: ReactNode; label: string }

/** What a tree's node shows (a tree API's node fits). */
export interface TreeViewNode {
  id: number
  parent_id: number | null
  kind?: string
  name?: string
  active?: boolean
  auto_created?: boolean
  child_count: number
}

export interface TreeViewProps<N extends TreeViewNode> {
  'aria-label': string
  /** A level: the nodes under `parent` (null: the roots). Asked once per node, on its first opening. */
  load: (parent: number | null) => Promise<N[]>
  kinds?: Record<string, TreeKind>
  selected?: number | null
  onSelect?: (node: N) => void
  /** After the name (e.g. "to review"). */
  badge?: (node: N) => ReactNode
  /** A change of it loads everything again (after an add, a move…); an answer to an older one is dropped. */
  version?: number
}

type Row<N> = { node: N; level: number; setsize: number; posinset: number }
type Note = { note: 'loading' | 'error'; parent: number | null; level: number }
// Levels and failures as loaded for one `version` (another version's are not shown).
type Loaded<N> = { version: number; levels: Map<number | null, N[]>; failed: Set<number | null> }

/** A tree in the WAI-ARIA pattern: ↑ ↓ move, → opens (then goes to the first child), ← closes (then goes to the
 *  parent), Home / End, letters go to the next name starting with them, Enter or Space chooses. One item is in the
 *  tab order. Children are loaded when a node first opens; a level still loading, or that failed (with Retry), says so
 *  in a row of its own. */
export function TreeView<N extends TreeViewNode>({ load, kinds = {}, selected = null, onSelect, badge, version = 0, ...rest }: TreeViewProps<N>) {
  const [loaded, setLoaded] = useState<Loaded<N>>({ version, levels: new Map(), failed: new Set() })
  const [open, setOpen] = useState<Set<number>>(new Set())
  // Rows are found by a key: a node's "n<id>", a level's note (loading, or failed with Retry) "x<parent>".
  const [focus, setFocus] = useState<string | null>(null)
  const items = useRef(new Map<string, HTMLLIElement>())
  const typed = useRef({ text: '', at: 0 })

  const fetchLevel = useCallback((parent: number | null, asked: number) => {
    const keep = (change: (l: Loaded<N>) => void) => setLoaded((l) => {
      if (asked < l.version) return l  // an older version's answer: dropped
      const next = asked > l.version ? { version: asked, levels: new Map<number | null, N[]>(), failed: new Set<number | null>() }
        : { version: l.version, levels: new Map(l.levels), failed: new Set(l.failed) }
      change(next)
      return next
    })
    load(parent).then(
      (nodes) => keep((l) => { l.levels.set(parent, nodes); l.failed.delete(parent) }),
      () => keep((l) => { l.failed.add(parent) }),
    )
  }, [load])
  useEffect(() => {  // the roots and every open level, for this version
    fetchLevel(null, version)
    open.forEach((id) => fetchLevel(id, version))
  }, [version])  // eslint-disable-line react-hooks/exhaustive-deps -- only when told

  const current = useMemo(() => (loaded.version === version ? loaded
    : { version, levels: new Map<number | null, N[]>(), failed: new Set<number | null>() }), [loaded, version])
  const [rows, shown] = useMemo(() => {
    const out: Row<N>[] = []
    const all: (Row<N> | Note)[] = []
    const walk = (parent: number | null, level: number) => {
      const nodes = current.levels.get(parent)
      if (!nodes) { all.push({ note: current.failed.has(parent) ? 'error' : 'loading', parent, level }); return }
      nodes.forEach((node, i) => {
        const row = { node, level, setsize: nodes.length, posinset: i + 1 }
        out.push(row); all.push(row)
        if (open.has(node.id) && node.child_count > 0) walk(node.id, level + 1)
      })
    }
    walk(null, 1)
    return [out, all] as const
  }, [current, open])
  const keyOf = (item: Row<N> | Note) => ('note' in item ? `x${item.parent}` : `n${item.node.id}`)
  const nav = shown.map(keyOf)  // ↑ ↓ Home End go through every row, notes too (a Retry is reached)
  // The one item in the tab order: the focused one, else the chosen one — while it is shown (a node moved under a closed
  // parent, or gone, is not): else the first row, so the tree is always reachable by Tab.
  const focused = [focus, selected == null ? null : `n${selected}`].find((k) => k != null && nav.includes(k)) ?? nav[0] ?? null
  const go = (key: string | undefined) => { if (key !== undefined) { setFocus(key); items.current.get(key)?.focus() } }
  const step = (key: string, e: KeyboardEvent): boolean => {
    const at = nav.indexOf(key)
    const to = e.key === 'ArrowDown' ? nav[at + 1] : e.key === 'ArrowUp' ? nav[at - 1] : e.key === 'Home' ? nav[0]
      : e.key === 'End' ? nav[nav.length - 1] : undefined
    if (to === undefined && !['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return false
    go(to)
    return true
  }
  const toggle = (node: N, to?: boolean) => {
    const next = to ?? !open.has(node.id)
    setOpen((s) => { const n = new Set(s); if (next) n.add(node.id); else n.delete(node.id); return n })
    if (next && !current.levels.has(node.id)) fetchLevel(node.id, version)
  }

  const onKey = (row: Row<N>, i: number) => (e: KeyboardEvent) => {
    const { node } = row
    const key = e.key
    const me = `n${node.id}`
    if (step(me, e)) { /* moved along the rows */ }
    else if (key === 'ArrowRight') { if (node.child_count > 0 && !open.has(node.id)) toggle(node, true); else if (open.has(node.id)) go(nav[nav.indexOf(me) + 1]) }
    else if (key === 'ArrowLeft') { if (open.has(node.id)) toggle(node, false); else if (node.parent_id != null) go(`n${node.parent_id}`) }
    else if (key === 'Enter' || key === ' ') onSelect?.(node)
    else if (key.length === 1 && /\S/.test(key) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const now = Date.now()
      typed.current = { text: (now - typed.current.at < 600 ? typed.current.text : '') + key.toLowerCase(), at: now }
      const order = [...rows.slice(i + 1), ...rows.slice(0, i + 1)]
      const hit = order.find((r) => (r.node.name ?? '').toLowerCase().startsWith(typed.current.text))
        ?? order.find((r) => (r.node.name ?? '').toLowerCase().startsWith(key.toLowerCase()))
      go(hit ? `n${hit.node.id}` : undefined)
    } else return
    e.preventDefault()
    e.stopPropagation()
  }

  return (
    <ul role="tree" aria-label={rest['aria-label']} className="text-sm">
      {shown.map((item) => {
        if ('note' in item) {
          return (
            // A row of the tree itself (a treeitem, in its level): "Loading…", or "Couldn't load — Retry" (Enter or a click).
            <li key={keyOf(item)} role="treeitem" aria-level={item.level} aria-disabled={item.note === 'loading' || undefined}
              tabIndex={focused === keyOf(item) ? 0 : -1} data-tree-note={item.note}
              ref={(el) => { if (el) items.current.set(keyOf(item), el); else items.current.delete(keyOf(item)) }}
              onFocus={() => setFocus(keyOf(item))}
              onClick={item.note === 'error' ? () => fetchLevel(item.parent, version) : undefined}
              onKeyDown={(e) => {
                const done = step(keyOf(item), e)
                  || (e.key === 'ArrowLeft' && item.parent != null && (go(`n${item.parent}`), true))
                  || ((e.key === 'Enter' || e.key === ' ') && item.note === 'error' && (fetchLevel(item.parent, version), true))
                if (done) { e.preventDefault(); e.stopPropagation() }
              }}
              className={cn('flex items-center gap-2 rounded py-1 text-xs outline-none focus-visible:ring-2 focus-visible:ring-primary-600',
                item.note === 'error' ? 'cursor-pointer text-primary-700 hover:bg-primary-50' : 'text-neutral-500')}
              style={{ paddingLeft: (item.level - 1) * 16 + 24 }}>
              <span aria-live="polite">{item.note === 'loading' ? 'Loading…' : "Couldn't load — Retry"}</span>
            </li>
          )
        }
        const row = item
        const i = rows.indexOf(row)
        const { node, level } = row
        const kind = node.kind ? kinds[node.kind] : undefined
        const isOpen = open.has(node.id)
        return (
          <li key={node.id} role="treeitem" aria-level={level} aria-setsize={row.setsize} aria-posinset={row.posinset}
            aria-expanded={node.child_count > 0 ? isOpen : undefined} aria-selected={selected === node.id}
            tabIndex={focused === `n${node.id}` ? 0 : -1} data-tree-node={node.id}
            ref={(el) => { if (el) items.current.set(`n${node.id}`, el); else items.current.delete(`n${node.id}`) }}
            onKeyDown={onKey(row, i)} onFocus={() => setFocus(`n${node.id}`)}
            onClick={() => { setFocus(`n${node.id}`); onSelect?.(node) }}
            className={cn('flex cursor-pointer items-center gap-1.5 rounded px-1 py-1 outline-none focus-visible:ring-2 focus-visible:ring-primary-600',
              selected === node.id ? 'bg-primary-50 text-primary-800' : 'hover:bg-neutral-50', node.active === false && 'text-neutral-400')}
            style={{ paddingLeft: (level - 1) * 16 + 4 }}>
            <span className="inline-flex w-4 flex-none justify-center text-neutral-500"
              onClick={(e) => { e.stopPropagation(); if (node.child_count > 0) toggle(node) }}>
              {node.child_count > 0 ? (isOpen ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />) : null}
            </span>
            {kind && <span role="img" aria-label={kind.label} title={kind.label} className="inline-flex flex-none text-neutral-500">{kind.icon}</span>}
            <span className="min-w-0 truncate">{node.name ?? `#${node.id}`}</span>
            {node.child_count > 0 && <span className="flex-none text-xs text-neutral-400">{node.child_count}</span>}
            {node.active === false && <span className="flex-none text-xs text-neutral-400">archived</span>}
            {badge?.(node)}
          </li>
        )
      })}
    </ul>
  )
}
