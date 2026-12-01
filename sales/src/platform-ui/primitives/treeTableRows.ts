import type { TreeColumn, TreeLine, TreeTableNode } from './TreeTable'

/** The rows shown as CSV lines: a Level and the name, then each column's `text` (empty without one). */
export function treeTableRows<N extends TreeTableNode>(lines: TreeLine<N>[], columns: TreeColumn<N>[], nameHeader = 'Name'): string[][] {
  return [
    ['Level', nameHeader, ...columns.map((c) => c.header)],
    ...lines.map((l) => [String(l.level), l.node.name ?? `#${l.node.id}`, ...columns.map((c) => (c.text ? c.text(l) : ''))]),
  ]
}
