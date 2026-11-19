import { useNavigate } from 'react-router-dom'
import { Plus } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Alert, Badge, Button, EmptyState, LoadingState, PageHeader, SortTh, TBody, THead, Table, TableScroll, Td, Tr,
  useSortableRows,
} from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { CYCLE_STATUS_LABEL, CYCLE_TYPE_LABEL, type CycleRow, cycleApi, useCycles } from '@/lib/performance'

type Key = 'name' | 'type' | 'period' | 'status' | 'reviews' | 'completion' | 'overdue'

export function CycleStatus({ status }: { status: string }) {
  const tone = status === 'launched' ? 'blue' : status === 'closed' ? 'success' : status === 'cancelled' ? 'neutral' : 'outline'
  return <Badge variant={tone}>{CYCLE_STATUS_LABEL[status] ?? status}</Badge>
}

function defaults(): Parameters<typeof cycleApi.create>[0] {
  // Next half-year, with the usual follow-up dates; HR edits them before launch.
  const now = new Date()
  const firstHalf = now.getMonth() < 6
  const year = now.getFullYear()
  const start = firstHalf ? `${year}-01-01` : `${year}-07-01`
  const end = firstHalf ? `${year}-06-30` : `${year}-12-31`
  const after = (iso: string, days: number) => {
    const d = new Date(`${iso}T00:00:00Z`)
    d.setUTCDate(d.getUTCDate() + days)
    return d.toISOString().slice(0, 10)
  }
  return {
    name: `${year} ${firstHalf ? 'Semi-annual' : 'Annual'}`, type: firstHalf ? 'semi_annual' : 'annual',
    period_start: firstHalf ? start : `${year}-01-01`, period_end: end,
    assessment_due: after(end, 15), share_due: after(end, 31), ack_due: after(end, 46),
    population: {}, form_overrides: {},
  }
}

/** PR-CYC-01 / PR-TRK-01: every cycle, with where it stands (HR). */
export default function CyclesPage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { data, isLoading, error } = useCycles()
  const create = useMutation({
    mutationFn: () => cycleApi.create(defaults()),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['perf', 'cycles'] }); navigate(`/performance/cycles/${r.id}`) },
  })
  const { rows, sort, onSort } = useSortableRows<CycleRow, Key>(data?.items, {
    name: (c) => c.name, type: (c) => c.type, period: (c) => c.period_end, status: (c) => c.status,
    reviews: (c) => c.reviews, completion: (c) => c.completion, overdue: (c) => c.overdue,
  })
  return (
    <>
      <PageHeader title="Review cycles" description="Semi-annual and annual reviews: who is in, on which form, and where every review stands."
        actions={<Button size="md" disabled={create.isPending} onClick={() => create.mutate()}><Plus className="h-4 w-4" />New cycle</Button>} />
      {(error || create.error) && <Alert tone="danger">{((error || create.error) as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : rows.length === 0 ? <EmptyState title="No cycles yet" description="Create one to start semi-annual or annual reviews." /> : (
        <TableScroll>
          <Table>
            <THead>
              <Tr>
                <SortTh label="Cycle" sortKey="name" sort={sort} onSort={onSort} />
                <SortTh label="Type" sortKey="type" sort={sort} onSort={onSort} />
                <SortTh label="Review period" sortKey="period" sort={sort} onSort={onSort} />
                <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} />
                <SortTh label="Reviews" sortKey="reviews" sort={sort} onSort={onSort} align="right" />
                <SortTh label="Complete" sortKey="completion" sort={sort} onSort={onSort} align="right" />
                <SortTh label="Overdue" sortKey="overdue" sort={sort} onSort={onSort} align="right" />
              </Tr>
            </THead>
            <TBody>
              {rows.map((c) => (
                <Tr key={c.id} interactive onClick={() => navigate(`/performance/cycles/${c.id}`)}>
                  <Td className="font-medium text-fg">{c.name}</Td>
                  <Td>{CYCLE_TYPE_LABEL[c.type]}</Td>
                  <Td className="whitespace-nowrap">{formatDate(c.period_start)} – {formatDate(c.period_end)}</Td>
                  <Td><CycleStatus status={c.status} /></Td>
                  <Td align="right">{c.reviews ?? '—'}</Td>
                  <Td align="right">{c.completion !== undefined ? `${c.completion}%` : '—'}</Td>
                  <Td align="right">{c.overdue ?? '—'}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
      )}
    </>
  )
}
