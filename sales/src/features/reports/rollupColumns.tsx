import { Button, MoneyCell, NumberCell, formatMoney, formatNumber, type Filter, type TreeColumn, type TreeLine } from '@/platform-ui'
import type { Measures, RollupLevel, RollupRow, RollupTree } from './rollupApi'

// The report's columns and its links into the Orders list (SalesRollupPage).

/** The Orders list's tree field for each tree (its `under` filter, sales-api order_views.py). */
const FIELD: Record<RollupTree, { name: string; label: string }> = {
  'customer-groups': { name: 'customer_group', label: 'Customer group' },
  places: { name: 'place', label: 'Place' },
}

/** The Orders list's filters for a node's orders (null: the orders filed nowhere in the tree): the same orders the report
 *  counts — received on its days, Status neither Draft nor Cancelled. */
export function ordersFilters(level: Pick<RollupLevel, 'tree' | 'from' | 'to' | 'received_between' | 'excluded_statuses'>,
  node: { id: number; name: string } | null): Filter[] {
  const field = FIELD[level.tree]
  const days = level.from === level.to ? level.from : `${level.from} – ${level.to}`
  return [
    node ? { field: field.name, op: 'under', value: [String(node.id)], label: `${field.label} under ${node.name}` }
      : { field: field.name, op: 'is_null', value: null, label: `No ${field.label.toLowerCase()}` },
    { field: 'first_received_at', op: 'between', value: level.received_between, label: `Received ${days}` },
    { field: 'order_status', op: 'not_in', value: level.excluded_statuses, label: `Status not ${level.excluded_statuses.join(' or ')}` },
  ]
}

/** A value: one amount, or each currency's when the range holds several (never added together). */
export const valueText = (m: Measures) => m.value ?? Object.entries(m.values).map(([c, v]) => formatMoney(v, c)).join(' · ')

/** A row's value as a share of the row it is under (a root's: of the whole tree's total); null when there is no one
 *  value (several currencies) or that is 0. */
export function shareOf(line: TreeLine<RollupRow>, total: string | null): number | null {
  const whole = Number(line.parent ? line.parent.value : total)
  return line.node.value != null && whole > 0 ? Number(line.node.value) / whole : null
}
const percent = (s: number | null) => (s == null ? '' : `${(s * 100).toFixed(1)}%`)
const LINK = 'h-auto px-0 text-primary-700 underline-offset-2 hover:underline'
export const GOODS_HELP = 'Before shipping; online net of refunds; retail at PO price'

export function rollupColumns(total: string | null, onOrders: (row: RollupRow) => void): TreeColumn<RollupRow>[] {
  return [
    { id: 'orders', header: 'Orders', text: (l) => String(l.node.orders),
      // A node's orders open in the Orders list; the parent's own row ("at … itself") is not a node.
      cell: ({ node }) => (node.orders > 0 && node.id > 0
        ? <Button size="sm" variant="ghost" tabIndex={-1} className={LINK} aria-label={`Open the ${node.orders} orders under ${node.name}`}
          onClick={() => onOrders(node)}><NumberCell value={node.orders} /></Button>
        : <NumberCell value={node.orders} />) },
    { id: 'ea', header: 'Shipped EA (net of returns)', text: (l) => String(l.node.ea), cell: ({ node }) => <NumberCell value={node.ea} /> },
    { id: 'value', header: 'Goods value', help: GOODS_HELP, text: (l) => l.node.value ?? valueText(l.node),
      cell: ({ node }) => (node.value != null ? <MoneyCell amount={node.value} /> : valueText(node)) },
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
    formatNumber(m.ea), m.value != null ? <MoneyCell key="v" amount={m.value} /> : valueText(m), '',
  ]
}
