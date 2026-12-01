import { Button, MoneyCell, NumberCell, formatNumber, type Filter, type TreeColumn, type TreeLine } from '@/platform-ui'
import type { Measures, RollupLevel, RollupRow, RollupTree, ValueBasis } from './rollupApi'

// The report's columns and its links into the Orders list (SalesRollupPage).

/** The Orders list's tree field for each tree (its `under` filter, sales-api order_views.py). */
const FIELD: Record<RollupTree, { name: string; label: string }> = {
  'customer-groups': { name: 'customer_group', label: 'Customer group' },
  places: { name: 'place', label: 'Place' },
}

/** The Orders list's filters for a node's orders (null: the orders filed nowhere in the tree) on the report's days. */
export function ordersFilters(level: Pick<RollupLevel, 'tree' | 'from' | 'to' | 'received_between'>, node: { id: number; name: string } | null): Filter[] {
  const field = FIELD[level.tree]
  const days = level.from === level.to ? level.from : `${level.from} – ${level.to}`
  return [
    node ? { field: field.name, op: 'under', value: [String(node.id)], label: `${field.label} under ${node.name}` }
      : { field: field.name, op: 'is_null', value: null, label: `No ${field.label.toLowerCase()}` },
    { field: 'first_received_at', op: 'between', value: level.received_between, label: `Received ${days}` },
  ]
}

/** "3 by the order's total · 2 invoiced · 1 not invoiced yet" (what a value is made of). */
export function basisText(b: ValueBasis): string {
  const parts = [[b.order_total, "by the order's total"], [b.invoiced, 'invoiced'], [b.not_invoiced, 'not invoiced yet']] as const
  return parts.filter(([n]) => n > 0).map(([n, t]) => `${n} ${t}`).join(' · ') || 'No order'
}

/** A row's value as a share of the row it is under (a root's: of the whole tree's total); null when that is 0. */
export function shareOf(line: TreeLine<RollupRow>, total: string): number | null {
  const whole = Number(line.parent ? line.parent.value : total)
  return whole > 0 ? Number(line.node.value) / whole : null
}
const LINK = 'h-auto px-0 text-primary-700 underline-offset-2 hover:underline'
const percent = (s: number | null) => (s == null ? '' : `${(s * 100).toFixed(1)}%`)

export function rollupColumns(total: string, onOrders: (row: RollupRow) => void): TreeColumn<RollupRow>[] {
  return [
    { id: 'orders', header: 'Orders', text: (l) => String(l.node.orders),
      cell: ({ node }) => (node.orders > 0
        ? <Button size="sm" variant="ghost" className={LINK} aria-label={`Open the ${node.orders} orders under ${node.name}`}
          onClick={() => onOrders(node)}><NumberCell value={node.orders} /></Button>
        : <NumberCell value={0} />) },
    { id: 'ea', header: 'Shipped EA', text: (l) => String(l.node.ea), cell: ({ node }) => <NumberCell value={node.ea} /> },
    { id: 'value', header: 'Value', text: (l) => l.node.value,
      cell: ({ node }) => <span title={basisText(node.value_basis)}><MoneyCell amount={node.value} /></span> },
    { id: 'share', header: '% of parent', text: (l) => percent(shareOf(l, total)), cell: (l) => percent(shareOf(l, total)) },
  ]
}

/** A line of measures as the table's footer cells (the name's first): e.g. the orders filed nowhere. */
export function measureCells(name: string, m: Measures, onOrders?: () => void) {
  return [
    name,
    m.orders > 0 && onOrders
      ? <Button key="o" size="sm" variant="ghost" className={LINK} aria-label={`Open the ${m.orders} orders: ${name}`} onClick={onOrders}>{formatNumber(m.orders)}</Button>
      : formatNumber(m.orders),
    formatNumber(m.ea), <MoneyCell key="v" amount={m.value} />, '',
  ]
}
