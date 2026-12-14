import { ChevronDown, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { cn } from '../lib/cn'
import type { TreeKind } from './TreeView'

/** What a tree table's row needs: its id, how many it has under it, and (shown in the first column) a name and kind. */
export interface TreeTableNode {
  id: number
  name?: string
  kind?: string
  active?: boolean
  child_count: number
}

/** A row as shown: its node, its depth (1: the roots) and the row it is under (null: a root). */
export interface TreeLine<N> { node: N; level: number; parent: N | null }

/** A column after the name: its header (and what the header means, on hover), its cell, its text for an export. */
export interface TreeColumn<N> {
  id: string
  header: string
  help?: string
  cell: (line: TreeLine<N>) => ReactNode
  text?: (line: TreeLine<N>) => string
}

type Note<N> = { note: 'loading' | 'error'; parent: N; level: number }
type Shown<N> = (TreeLine<N> & { setsize: number; posinset: number }) | Note<N>
type Loaded<N> = { key: string; levels: Map<number, N[]>; failed: Set<number>; open: Set<number> }

const isNote = <N,>(s: Shown<N>): s is Note<N> => 'note' in s
const fresh = <N,>(key: string): Loaded<N> => ({ key, levels: new Map(), failed: new Set(), open: new Set() })
const keyOf = <N extends TreeTableNode>(s: Shown<N>) => (isNote(s) ? `x${s.parent.id}` : `n${s.node.id}`)

export interface TreeTableProps<N extends TreeTableNode> {
  ariaLabel: string
  /** The first level (read by the page, with whatever it shows above the table). */
  roots: N[]
  /** The rows under `parent`: asked the first time it opens (again after a failure, by Retry, or a new `version`). */
  load: (parent: N) => Promise<N[]>
  columns: TreeColumn<N>[]
  nameHeader?: string
  kinds?: Record<string, TreeKind>
  /** When it changes, every row closes and what was loaded is dropped (an answer for the old key is ignored). */
  resetKey?: string
  /** When it changes (the roots were read again), every open row's rows are read again; they stay open. */
  version?: number
  /** The rows shown, in order (e.g. for an export of what is on screen). */
  onShown?: (lines: TreeLine<N>[]) => void
  /** One cell per column, the name's first, under the rows (e.g. a line for what is in no node). */
  footer?: ReactNode[]
  emptyTitle?: string
}

/** A tree whose rows carry figures (a roll-up report), as a WAI-ARIA treegrid: a row opened by its chevron or → shows
 *  the rows under it, loaded then with a "Loading…" or "Couldn't load — Retry" row in their place meanwhile. Keys on a
 *  row: ↑ ↓ the next / previous row, → opens (then goes to the first row under it), ← closes (then goes to the row
 *  above it), Home / End. One row is in the tab order. */
export function TreeTable<N extends TreeTableNode>({
  ariaLabel, roots, load, columns, nameHeader = 'Name', kinds = {}, resetKey = '', version = 0, onShown, footer, emptyTitle = 'Nothing here',
}: TreeTableProps<N>) {
  const [state, setState] = useState<Loaded<N>>(() => fresh(resetKey))
  // A new key: everything closes, what was loaded is dropped (set while rendering: React renders again at once).
  if (state.key !== resetKey) setState(fresh<N>(resetKey))
  const current = state
  const asked = useRef(new Set<string>())  // "key|id|version" being loaded: a second click does not ask again
  const [focus, setFocus] = useState<string | null>(null)
  const rowsEl = useRef(new Map<string, HTMLTableRowElement>())
  const change = useCallback((key: string, edit: (l: Loaded<N>) => void) => setState((s) => {
    if (s.key !== key) return s  // an answer for what was shown before: dropped
    const next = { ...s, levels: new Map(s.levels), failed: new Set(s.failed), open: new Set(s.open) }
    edit(next)
    return next
  }), [])

  const fetchLevel = useCallback((node: N, v: number) => {
    const key = resetKey
    const ask = `${key}|${node.id}|${v}`
    if (asked.current.has(ask)) return
    asked.current.add(ask)
    load(node).then(
      (rows) => change(key, (l) => { l.levels.set(node.id, rows); l.failed.delete(node.id) }),
      () => change(key, (l) => { l.failed.add(node.id) }),
    ).finally(() => { asked.current.delete(ask) })
  }, [load, resetKey, change])

  // The roots were read again: the open rows' rows too (kept on screen until the new ones come).
  const seen = useRef(version)
  useEffect(() => {
    if (seen.current === version) return
    seen.current = version
    const node = (id: number) => [...roots, ...[...state.levels.values()].flat()].find((n) => n.id === id)
    state.open.forEach((id) => { const n = node(id); if (n) fetchLevel(n, version) })
  }, [version])  // eslint-disable-line react-hooks/exhaustive-deps -- only when told

  const toggle = (node: N, to?: boolean) => {
    const opening = to ?? !current.open.has(node.id)
    change(resetKey, (l) => { if (opening) l.open.add(node.id); else l.open.delete(node.id) })
    if (opening && !current.levels.has(node.id)) fetchLevel(node, version)
  }
  const retry = (node: N) => {
    change(resetKey, (l) => { l.failed.delete(node.id) })
    fetchLevel(node, version)
  }

  const shown = useMemo(() => {
    const out: Shown<N>[] = []
    const walk = (nodes: N[], parent: N | null, level: number) => nodes.forEach((node, i) => {
      out.push({ node, level, parent, setsize: nodes.length, posinset: i + 1 })
      if (!current.open.has(node.id) || node.child_count === 0) return
      const under = current.levels.get(node.id)
      if (under) walk(under, node, level + 1)
      else out.push({ note: current.failed.has(node.id) ? 'error' : 'loading', parent: node, level: level + 1 })
    })
    walk(roots, null, 1)
    return out
  }, [roots, current])
  const lines = useMemo(() => shown.filter((s): s is TreeLine<N> & { setsize: number; posinset: number } => !isNote(s))
    .map(({ node, level, parent }) => ({ node, level, parent })), [shown])
  useEffect(() => { onShown?.(lines) }, [lines, onShown])

  const nav = shown.map(keyOf)
  const tabStop = (focus && nav.includes(focus) ? focus : nav[0]) ?? null
  const go = (key: string | undefined) => { if (key !== undefined) { setFocus(key); rowsEl.current.get(key)?.focus() } }
  const onKey = (s: Shown<N>) => (e: KeyboardEvent) => {
    if (e.target !== e.currentTarget) return  // a key in a cell's button is the button's
    const me = keyOf(s)
    const at = nav.indexOf(me)
    const k = e.key
    if (k === 'ArrowDown') go(nav[at + 1])
    else if (k === 'ArrowUp') go(nav[at - 1])
    else if (k === 'Home') go(nav[0])
    else if (k === 'End') go(nav[nav.length - 1])
    else if (isNote(s)) {
      if (k === 'ArrowLeft') go(`n${s.parent.id}`)
      else if ((k === 'Enter' || k === ' ') && s.note === 'error') retry(s.parent)
      else return
    } else if (k === 'ArrowRight') {
      if (s.node.child_count > 0 && !current.open.has(s.node.id)) toggle(s.node, true)
      else if (current.open.has(s.node.id)) go(nav[at + 1])
    } else if (k === 'ArrowLeft') {
      if (current.open.has(s.node.id)) toggle(s.node, false)
      else if (s.parent) go(`n${s.parent.id}`)
    } else if ((k === 'Enter' || k === ' ') && s.node.child_count > 0) toggle(s.node)
    else return
    e.preventDefault()
  }
  const rowProps = (s: Shown<N>) => {
    const key = keyOf(s)
    return {
      tabIndex: tabStop === key ? 0 : -1, onKeyDown: onKey(s), onFocus: () => setFocus(key),
      ref: (el: HTMLTableRowElement | null) => { if (el) rowsEl.current.set(key, el); else rowsEl.current.delete(key) },
      className: 'border-t border-neutral-100 outline-none focus-visible:bg-primary-50 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary-600',
    }
  }
  const pad = (level: number) => ({ paddingLeft: `${0.75 + (level - 1)}rem` })
  const cellCls = 'px-3 py-1.5 align-middle'

  return (
    <div className="overflow-x-auto rounded-lg border border-neutral-200 bg-white">
      <table role="treegrid" aria-label={ariaLabel} className="w-full text-xs">
        <thead className="bg-neutral-50 text-left text-xs uppercase tracking-wide text-neutral-600">
          <tr>
            <th scope="col" className={cellCls}>{nameHeader}</th>
            {columns.map((c) => <th key={c.id} scope="col" title={c.help} className={cn(cellCls, 'text-right')}>{c.header}</th>)}
          </tr>
        </thead>
        <tbody>
          {shown.length === 0 && <tr><td colSpan={columns.length + 1} className={cn(cellCls, 'py-6 text-center text-neutral-500')}>{emptyTitle}</td></tr>}
          {shown.map((s) => {
            if (isNote(s)) {
              return (
                <tr key={keyOf(s)} aria-level={s.level} data-tree-note={s.note} {...rowProps(s)}>
                  <td role="gridcell" colSpan={columns.length + 1} className={cellCls} style={pad(s.level + 1)}>
                    {s.note === 'loading'
                      ? <span className="text-neutral-500">Loading…</span>
                      : <button type="button" tabIndex={-1} className="text-primary-700 hover:underline" onClick={() => retry(s.parent)}>Couldn't load — Retry</button>}
                  </td>
                </tr>
              )
            }
            const { node, level } = s
            const kind = node.kind ? kinds[node.kind] : undefined
            const open = current.open.has(node.id)
            const label = node.name ?? `#${node.id}`
            return (
              <tr key={keyOf(s)} aria-level={level} aria-setsize={s.setsize} aria-posinset={s.posinset}
                aria-expanded={node.child_count > 0 ? open : undefined} data-tree-row={node.id} {...rowProps(s)}>
                <td role="gridcell" className={cellCls} style={pad(level)}>
                  <span className="inline-flex min-w-0 items-center gap-1.5">
                    {node.child_count > 0
                      ? <button type="button" tabIndex={-1} aria-expanded={open} aria-label={`${open ? 'Close' : 'Open'} ${label}`} onClick={() => toggle(node)}
                        className="inline-flex h-5 w-5 flex-none items-center justify-center rounded text-neutral-500 hover:bg-neutral-100">
                        {open ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
                      </button>
                      : <span className="w-5 flex-none" aria-hidden />}
                    {kind && <span role="img" aria-label={kind.label} title={kind.label} className="inline-flex flex-none text-neutral-500">{kind.icon}</span>}
                    <span className={node.active === false ? 'truncate text-neutral-400' : 'truncate'}>{label}</span>
                  </span>
                </td>
                {columns.map((c) => <td key={c.id} role="gridcell" className={cn(cellCls, 'text-right tabular-nums')}>{c.cell(s)}</td>)}
              </tr>
            )
          })}
        </tbody>
        {footer && (
          <tfoot className="border-t border-neutral-200 bg-neutral-50 font-medium">
            <tr>{footer.map((f, i) => <td key={i} className={cn(cellCls, i > 0 && 'text-right tabular-nums')}>{f}</td>)}</tr>
          </tfoot>
        )}
      </table>
    </div>
  )
}
