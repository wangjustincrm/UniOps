import { useCallback, useMemo, useState } from 'react'
import {
  Button, Callout, Cluster, Columns, DateRangeField, PageHeader, QueryState, Stack, StatCard, TreeTable, csvFile, formatNumber, formatMoney,
  saveFile, treeTableRows, useLookup, useOpenView, type DateRangeValue, type TreeLine,
} from '@/platform-ui'
import { CUSTOMER_KINDS, PLACE_KINDS } from '@/features/trees/trees'
import { fetchRollup, thisYear, type RollupLevel, type RollupRow, type RollupTree } from './rollupApi'
import { measureCells, ordersFilters, rollupColumns } from './rollupColumns'

const TREES: { value: RollupTree; label: string; name: string }[] = [
  { value: 'customer-groups', label: 'Customer groups', name: 'Customer group' },
  { value: 'places', label: 'Places', name: 'Place' },
]

/** Sales by customer group / place (design step 3 P3b, user 2026-12-01): a tree's nodes with the orders received in the
 *  days chosen that are filed at each or below it, their shipped EA and value; a row opens to the rows under it, and an
 *  order count opens those orders in the Orders list. */
export default function SalesRollupPage() {
  const [tree, setTree] = useState<RollupTree>('customer-groups')
  const [range, setRange] = useState<DateRangeValue>(thisYear)
  const days = range.from ? { from: range.from, to: range.to ?? range.from } : thisYear()
  const q = useLookup(['sales', 'reports', 'rollup', tree, days.from, days.to], () => fetchRollup(tree, days.from, days.to), { errors: 'inline' })
  const [shown, setShown] = useState<TreeLine<RollupRow>[]>([])
  const openView = useOpenView()
  const load = useCallback((n: RollupRow) => fetchRollup(tree, days.from, days.to, n.id).then((r) => r.rows), [tree, days.from, days.to])
  const which = TREES.find((t) => t.value === tree)!

  const openOrders = useCallback((level: RollupLevel, node: { id: number; name: string } | null) => {
    openView('/orders', 'orders', { name: `${node ? node.name : `No ${which.name.toLowerCase()}`} · Received ${level.from} – ${level.to}`,
      state: { filters: ordersFilters(level, node) } })
  }, [openView, which.name])
  const columns = useMemo(() => (q.data ? rollupColumns(q.data.totals.value, (row) => openOrders(q.data!, row)) : []), [q.data, openOrders])

  const exportCsv = (level: RollupLevel) => {
    const rows = treeTableRows(shown, columns, which.name)
    rows.push(['', `No ${which.name.toLowerCase()}`, String(level.unfiled.orders), String(level.unfiled.ea), level.unfiled.value, ''])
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
        <DateRangeField label="Received" value={range} onChange={(v) => setRange(v.from ? v : thisYear())} />
        {q.data && <Button size="sm" variant="secondary" onClick={() => exportCsv(q.data!)}>Export CSV</Button>}
      </Cluster>
      <Callout tone="neutral">
        Orders by the day they were received. Shipped EA is what the warehouse shipped. Value is an online order's own total;
        any other order's is what was invoiced (0 until it is). An order counts once in every group above it.
      </Callout>
      <QueryState q={q} skeleton="h-60">
        {(level) => (
          <Stack gap={4}>
            <Columns cols={2} md={4}>
              <StatCard label="Orders" count={formatNumber(level.totals.orders)} />
              <StatCard label="Shipped EA" count={formatNumber(level.totals.ea)} />
              <StatCard label="Value" count={formatMoney(level.totals.value)} />
              <StatCard label={`No ${which.name.toLowerCase()}`} count={formatNumber(level.unfiled.orders)}
                onOpen={level.unfiled.orders > 0 ? () => openOrders(level, null) : undefined} />
            </Columns>
            <TreeTable<RollupRow> ariaLabel={`Sales by ${which.name.toLowerCase()}`} roots={level.rows} load={load} columns={columns}
              nameHeader={which.name} kinds={tree === 'places' ? PLACE_KINDS : CUSTOMER_KINDS} resetKey={`${tree}|${days.from}|${days.to}`}
              onShown={setShown} emptyTitle="No group yet"
              footer={measureCells(`No ${which.name.toLowerCase()}`, level.unfiled, () => openOrders(level, null))} />
          </Stack>
        )}
      </QueryState>
    </Stack>
  )
}
