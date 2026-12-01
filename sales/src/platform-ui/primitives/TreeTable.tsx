import { ChevronDown, ChevronRight } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ColumnDef } from './DataTable'
import { LocalTable } from './LocalTable'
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

/** A column after the name: its header, its cell for a row (and, for an export, its plain text). */
export interface TreeColumn<N> {
  id: string
  header: string
  cell: (line: TreeLine<N>) => ReactNode
  text?: (line: TreeLine<N>) => string
}

type Note<N> = { note: 'loading' | 'error'; parent: N; level: number }
type Shown<N> = TreeLine<N> | Note<N>
type Loaded<N> = { key: string; levels: Map<number, N[]>; failed: Set<number>; open: Set<number> }

const isNote = <N,>(s: Shown<N>): s is Note<N> => 'note' in s
const fresh = <N,>(key: string): Loaded<N> => ({ key, levels: new Map(), failed: new Set(), open: new Set() })

export interface TreeTableProps<N extends TreeTableNode> {
  ariaLabel: string
  /** The first level (read by the page, with whatever it shows above the table). */
  roots: N[]
  /** The rows under `parent`: asked once, the first time it opens (again only after a failure, by Retry). */
  load: (parent: N) => Promise<N[]>
  columns: TreeColumn<N>[]
  nameHeader?: string
  kinds?: Record<string, TreeKind>
  /** When it changes, every row closes and what was loaded is dropped (an answer for the old key is ignored). */
  resetKey?: string
  /** The rows shown, in order (e.g. for an export of what is on screen). */
  onShown?: (lines: TreeLine<N>[]) => void
  /** One cell per column, the name's first, under the rows (e.g. a line for what is in no node). */
  footer?: ReactNode[]
  emptyTitle?: string
}

/** A tree whose rows carry figures (a roll-up report): the table's look, a row opened by its chevron to show the rows
 *  under it, loaded then — once — with a "Loading…" or "Couldn't load — Retry" row in their place meanwhile. */
export function TreeTable<N extends TreeTableNode>({
  ariaLabel, roots, load, columns, nameHeader = 'Name', kinds = {}, resetKey = '', onShown, footer, emptyTitle,
}: TreeTableProps<N>) {
  const [state, setState] = useState<Loaded<N>>(() => fresh(resetKey))
  // A new key: everything closes, what was loaded is dropped (set while rendering: React renders again at once).
  if (state.key !== resetKey) setState(fresh<N>(resetKey))
  const current = state
  const asked = useRef(new Set<string>())  // "key|id" being loaded: a second click does not ask again
  const change = useCallback((key: string, edit: (l: Loaded<N>) => void) => setState((s) => {
    if (s.key !== key) return s  // an answer for what was shown before: dropped
    const next = { ...s, levels: new Map(s.levels), failed: new Set(s.failed), open: new Set(s.open) }
    edit(next)
    return next
  }), [])

  const fetchLevel = useCallback((node: N) => {
    const key = resetKey
    const ask = `${key}|${node.id}`
    if (asked.current.has(ask)) return
    asked.current.add(ask)
    load(node).then(
      (rows) => change(key, (l) => { l.levels.set(node.id, rows); l.failed.delete(node.id) }),
      () => change(key, (l) => { l.failed.add(node.id) }),
    ).finally(() => { asked.current.delete(ask) })
  }, [load, resetKey, change])

  const toggle = (node: N) => {
    const opening = !current.open.has(node.id)
    change(resetKey, (l) => { if (opening) l.open.add(node.id); else l.open.delete(node.id) })
    if (opening && !current.levels.has(node.id)) fetchLevel(node)
  }
  const retry = (node: N) => {
    change(resetKey, (l) => { l.failed.delete(node.id) })
    fetchLevel(node)
  }

  const shown = useMemo(() => {
    const out: Shown<N>[] = []
    const walk = (nodes: N[], parent: N | null, level: number) => nodes.forEach((node) => {
      out.push({ node, level, parent })
      if (!current.open.has(node.id) || node.child_count === 0) return
      const under = current.levels.get(node.id)
      if (under) walk(under, node, level + 1)
      else out.push({ note: current.failed.has(node.id) ? 'error' : 'loading', parent: node, level: level + 1 })
    })
    walk(roots, null, 1)
    return out
  }, [roots, current])
  const lines = useMemo(() => shown.filter((s): s is TreeLine<N> => !isNote(s)), [shown])
  useEffect(() => { onShown?.(lines) }, [lines, onShown])

  const indent = (level: number) => ({ paddingLeft: (level - 1) * 16 })
  const nameColumn: ColumnDef<Shown<N>, unknown> = {
    id: 'name', header: nameHeader, enableSorting: false,
    cell: ({ row }) => {
      const s = row.original
      if (isNote(s)) {
        return s.note === 'loading'
          ? <span className="text-xs text-neutral-500" style={indent(s.level + 1)} data-tree-note="loading">Loading…</span>
          : <button type="button" className="text-xs text-primary-700 hover:underline" style={indent(s.level + 1)} data-tree-note="error"
            onClick={() => retry(s.parent)}>Couldn't load — Retry</button>
      }
      const { node, level } = s
      const kind = node.kind ? kinds[node.kind] : undefined
      const open = current.open.has(node.id)
      const label = node.name ?? `#${node.id}`
      return (
        <span className="inline-flex min-w-0 items-center gap-1.5" style={indent(level)} data-tree-row={node.id}>
          {node.child_count > 0
            ? <button type="button" aria-expanded={open} aria-label={`${open ? 'Close' : 'Open'} ${label}`} onClick={() => toggle(node)}
              className="inline-flex h-5 w-5 flex-none items-center justify-center rounded text-neutral-500 hover:bg-neutral-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600">
              {open ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
            </button>
            : <span className="w-5 flex-none" aria-hidden />}
          {kind && <span role="img" aria-label={kind.label} title={kind.label} className="inline-flex flex-none text-neutral-500">{kind.icon}</span>}
          <span className={node.active === false ? 'truncate text-neutral-400' : 'truncate'}>{label}</span>
        </span>
      )
    },
  }
  const table: ColumnDef<Shown<N>, unknown>[] = [nameColumn, ...columns.map((c): ColumnDef<Shown<N>, unknown> => ({
    id: c.id, header: c.header, enableSorting: false,
    cell: ({ row }) => (isNote(row.original) ? null : c.cell(row.original)),
  }))]
  return (
    <LocalTable<Shown<N>> ariaLabel={ariaLabel} columns={table} rows={shown} footer={footer} emptyTitle={emptyTitle}
      rowKey={(s) => (isNote(s) ? `x${s.parent.id}` : `n${s.node.id}`)} />
  )
}
