import { useCallback, useMemo, useState } from 'react'
import {
  Button, Callout, Cluster, Columns, DateRangeField, PageHeader, QueryState, Stack, StatCard, TreeTable, csvFile, formatNumber,
  saveFile, treeTableRows, useLookup, useOpenView, type DateRangeValue, type TreeLine,
} from '@/platform-ui'
import { CUSTOMER_KINDS, PLACE_KINDS } from '@/features/trees/trees'
import { fetchRollup, withHere, type RollupLevel, type RollupRow, type RollupTree } from './rollupApi'
import { measureCells, ordersFilters, rollupColumns, valueText } from './rollupColumns'

const TREES: { value: RollupTree; label: string; name: string }[] = [
  { value: 'customer-groups', label: 'Customer groups', name: 'Customer group' },
  { value: 'places', label: 'Places', name: 'Place' },
]

/** Sales by customer group / place (design step 3 P3b, user 2026-12-01): a tree's nodes with the orders received in the
 *  days chosen (not Draft nor Cancelled) that are filed at each or below it, their shipped EA and goods value; a row
 *  opens to the rows under it, and an order count opens those orders in the Orders list. */
export default function SalesRollupPage() {
  const [tree, setTree] = useState<RollupTree>('customer-groups')
  // null: the server's default (this year to today, the business day in Toronto), shown once it answers.
  const [days, setDays] = useState<{ from: string; to: string } | null>(null)
  const q = useLookup(['sales', 'reports', 'rollup', tree, days?.from ?? '', days?.to ?? ''], () => fetchRollup(tree, days), { errors: 'inline' })
  const [shown, setShown] = useState<TreeLine<RollupRow>[]>([])
  const openView = useOpenView()
  const which = TREES.find((t) => t.value === tree)!
  const asked = q.data ? { from: q.data.from, to: q.data.to } : days
  const [first, last] = [asked?.from, asked?.to]
  const load = useCallback((n: RollupRow) => fetchRollup(tree, first && last ? { from: first, to: last } : null, n.id).then(withHere),
    [tree, first, last])
  const range: DateRangeValue = asked ?? { from: null, to: null }

  const openOrders = useCallback((level: RollupLevel, node: { id: number; name: string } | null) => {
    openView('/orders', 'orders', { name: `${node ? node.name : `No ${which.name.toLowerCase()}`} · Received ${level.from} – ${level.to}`,
      state: { filters: ordersFilters(level, node) } })
  }, [openView, which.name])
  const columns = useMemo(() => (q.data ? rollupColumns(q.data.totals.value, (row) => openOrders(q.data!, row)) : []), [q.data, openOrders])

  const exportCsv = (level: RollupLevel) => {
    const rows = treeTableRows(shown, columns, which.name)
    rows.push(['', `No ${which.name.toLowerCase()}`, String(level.unfiled.orders), String(level.unfiled.ea), level.unfiled.value ?? valueText(level.unfiled), ''])
    saveFile(csvFile(rows, `sales-by-${tree}-${level.from}-${level.to}.csv`))
  }

  return (
    <Stack gap={4}>
      <PageHeader title="Sales by customer group / place" />
      <Cluster gap={2} align="center">
        <Cluster gap={1} role="group" aria-label="Tree">
          {TREES.map((t) => (
            <Button key={t.value} size="sm" variant={tree === t.value ? 'primary' : 'secondary'} aria-pressed={tree === t.value}
              onClick={() => setTree(t.value)}>{t.label}</Button>
          ))}
        </Cluster>
        <DateRangeField label="Received" value={range} onChange={(v) => setDays(v.from ? { from: v.from, to: v.to ?? v.from } : null)} />
        {q.data && <Button size="sm" variant="secondary" onClick={() => exportCsv(q.data!)}>Export CSV</Button>}
      </Cluster>
      <Callout tone="neutral">
        Orders by the day they were received, Draft and Cancelled left out. Shipped EA is what the warehouse shipped, net of
        returns. Goods value is before shipping: an online order's subtotal net of refunds, a retail order's lines at the PO
        price. An order counts once in every group above it.
      </Callout>
      {q.data && q.data.currencies.length > 1 && (
        <Callout tone="warning" title="Several currencies">
          These days hold orders in {q.data.currencies.join(' and ')}: each value is shown per currency, never added together.
        </Callout>
      )}
      <QueryState q={q} skeleton="h-60">
        {(level) => (
          <Stack gap={4}>
            <Columns cols={2} md={4}>
              <StatCard label="Orders" count={formatNumber(level.totals.orders)} />
              <StatCard label="Shipped EA (net of returns)" count={formatNumber(level.totals.ea)} />
              <StatCard label="Goods value" count={valueText(level.totals)} />
              <StatCard label={`No ${which.name.toLowerCase()}`} count={formatNumber(level.unfiled.orders)}
                onOpen={level.unfiled.orders > 0 ? () => openOrders(level, null) : undefined} />
            </Columns>
            <TreeTable<RollupRow> ariaLabel={`Sales by ${which.name.toLowerCase()}`} roots={level.rows} load={load} columns={columns}
              nameHeader={which.name} kinds={tree === 'places' ? PLACE_KINDS : CUSTOMER_KINDS} resetKey={`${tree}|${level.from}|${level.to}`}
              version={q.dataUpdatedAt} onShown={setShown} emptyTitle="No group yet"
              footer={measureCells(`No ${which.name.toLowerCase()}`, level.unfiled, () => openOrders(level, null))} />
          </Stack>
        )}
      </QueryState>
    </Stack>
  )
}
