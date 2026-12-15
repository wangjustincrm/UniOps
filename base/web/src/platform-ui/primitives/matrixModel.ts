// MatrixGrid's model, without React: the visible rows of a tree of rows, where the keyboard moves, a rectangle of
// cells, a column's roll-up. Kept apart so the rules are tested on their own.
import type { ReactNode } from 'react'

export interface MatrixColumn {
  id: string
  /** The column's name, in words (the header and every cell's accessible name start from it). */
  label: string
  /** What the header shows, when it is more than the label. */
  header?: ReactNode
}

export interface MatrixRow {
  id: string
  /** The row's name, in words. */
  label: string
  /** What the row header shows, when it is more than the label. */
  content?: ReactNode
  /** A short line under the row's name (e.g. "follows Contact"). */
  note?: ReactNode
  /** Rows under this one: a group row, expanded and collapsed with ← and →. */
  children?: MatrixRow[]
  /** A row without cells: only its header (a line that follows another row). */
  line?: boolean
}

export interface MatrixCell {
  row: string
  col: string
}

export interface VisibleRow {
  row: MatrixRow
  depth: number
  parent: string | null
}

/** The rows a person sees, top to bottom: a group's children only while it is expanded. */
export function visibleRows(rows: MatrixRow[], expanded: ReadonlySet<string>, depth = 0, parent: string | null = null): VisibleRow[] {
  return rows.flatMap((row) => [
    { row, depth, parent },
    ...(row.children?.length && expanded.has(row.id) ? visibleRows(row.children, expanded, depth + 1, row.id) : []),
  ])
}

/** Every group row's id (to expand everything). */
export function groupIds(rows: MatrixRow[]): string[] {
  return rows.flatMap((r) => (r.children?.length ? [r.id, ...groupIds(r.children)] : []))
}

/** A position: the row's index among the visible rows, and the column (0: the row header, 1…: the columns). */
export interface Position {
  r: number
  c: number
}

export type MoveKey = 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight' | 'Home' | 'End' | 'PageUp' | 'PageDown'

/** Where a key moves the focus. A row without cells keeps the focus on its header; PageUp / PageDown go to the previous
 *  or next top-level row (a module). Never past the edges. */
export function move(at: Position, key: MoveKey, rows: VisibleRow[], columns: number): Position {
  const last = rows.length - 1
  const cols = (r: number) => (rows[r]?.row.line ? 0 : columns)
  const clamp = (r: number, c: number): Position => ({ r, c: Math.max(0, Math.min(c, cols(r))) })
  switch (key) {
    case 'ArrowUp': return clamp(Math.max(0, at.r - 1), at.c)
    case 'ArrowDown': return clamp(Math.min(last, at.r + 1), at.c)
    case 'ArrowLeft': return clamp(at.r, at.c - 1)
    case 'ArrowRight': return clamp(at.r, at.c + 1)
    case 'Home': return { r: at.r, c: 0 }
    case 'End': return clamp(at.r, columns)
    case 'PageUp': {
      for (let r = at.r - 1; r >= 0; r--) if (rows[r].depth === 0) return clamp(r, at.c)
      return clamp(0, at.c)
    }
    case 'PageDown': {
      for (let r = at.r + 1; r <= last; r++) if (rows[r].depth === 0) return clamp(r, at.c)
      return clamp(last, at.c)
    }
  }
}

/** The cells of the rectangle between two positions (both corners included), skipping row headers and rows without
 *  cells. */
export function rectangle(a: Position, b: Position, rows: VisibleRow[], columns: { id: string }[]): MatrixCell[] {
  const [r0, r1] = [Math.min(a.r, b.r), Math.max(a.r, b.r)]
  const [c0, c1] = [Math.max(1, Math.min(a.c, b.c)), Math.max(a.c, b.c)]
  const out: MatrixCell[] = []
  for (let r = r0; r <= r1; r++) {
    if (rows[r].row.line) continue
    for (let c = c0; c <= c1; c++) out.push({ row: rows[r].row.id, col: columns[c - 1].id })
  }
  return out
}

export const sameCell = (a: MatrixCell, b: MatrixCell) => a.row === b.row && a.col === b.col

/** A column's state over several rows: every one, none, or some ('mixed', for aria-checked). Empty: false. */
export function rollUp(values: boolean[]): boolean | 'mixed' {
  if (values.length === 0) return false
  const on = values.filter(Boolean).length
  return on === 0 ? false : on === values.length ? true : 'mixed'
}
