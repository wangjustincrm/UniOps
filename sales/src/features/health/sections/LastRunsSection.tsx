import { LocalTable, QueryState, Section, columnsOf, useLookup, type ColumnDef } from '@/platform-ui'
import { fetchDashboard, type DashboardRead } from '../healthApi'

type RunRow = DashboardRead['runs'][number]
const col = columnsOf<RunRow>()
const runColumns: ColumnDef<RunRow, unknown>[] = [
  col.text('id', 'Run'),
  col.text('trigger', 'Trigger'),
  col.status('status', 'Status'),
  col.datetime('started_at', 'Started'),
  { accessorKey: 'error', header: 'Error', cell: ({ row }) => row.original.error ?? '' },
]

/** Health → Last runs (moved from Home, 2026-12-15): the five latest runs. */
export function LastRunsSection() {
  const dash = useLookup(['sales', 'dashboard'], fetchDashboard, { refetchInterval: 60_000, errors: 'inline' })
  return (
    <Section title="Last runs" plain level={2}>
      <QueryState q={dash} skeleton="h-24">
        {(d) => <LocalTable<RunRow> ariaLabel="Last runs" columns={runColumns} rows={d.runs} rowKey={(r) => r.id} emptyTitle="No run yet" />}
      </QueryState>
    </Section>
  )
}
