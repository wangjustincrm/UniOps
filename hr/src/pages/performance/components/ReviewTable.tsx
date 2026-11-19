import { useNavigate } from 'react-router-dom'
import { EmptyState, SortTh, TBody, THead, Table, TableScroll, Td, Th, Tr, useSortableRows } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { type ReviewRow, REASON_LABEL } from '@/lib/performance'
import { ReviewStatus, StageBadge } from './StageBadge'

type Key = 'number' | 'employee' | 'department' | 'checkpoint' | 'status' | 'due' | 'waiting' | 'start'

/** The one review list (standard list rules: sortable headers, locked header row). */
export function ReviewTable({ rows, empty, showCheckpoints = false, showReviewer = true }: {
  rows: ReviewRow[] | undefined
  empty: string
  showCheckpoints?: boolean
  showReviewer?: boolean
}) {
  const navigate = useNavigate()
  const { rows: sorted, sort, onSort } = useSortableRows<ReviewRow, Key>(rows, {
    number: (r) => r.number,
    employee: (r) => r.employee_name,
    department: (r) => r.department_name,
    checkpoint: (r) => r.current_round,
    status: (r) => r.stage_label ?? r.status,
    due: (r) => r.due_date,
    waiting: (r) => r.waiting_on,
    start: (r) => r.start_date,
  })
  if (rows && rows.length === 0) return <EmptyState size="compact" title={empty} />
  return (
    <TableScroll>
      <Table>
        <THead>
          <Tr>
            <SortTh label="Review" sortKey="number" sort={sort} onSort={onSort} />
            <SortTh label="Employee" sortKey="employee" sort={sort} onSort={onSort} />
            <SortTh label="Department" sortKey="department" sort={sort} onSort={onSort} />
            {showCheckpoints
              ? <Th>Checkpoints</Th>
              : <SortTh label="Checkpoint" sortKey="checkpoint" sort={sort} onSort={onSort} />}
            <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} />
            <SortTh label="Due" sortKey="due" sort={sort} onSort={onSort} />
            <SortTh label="Waiting on" sortKey="waiting" sort={sort} onSort={onSort} />
            {showReviewer && <Th>Reviewer</Th>}
            <SortTh label="Started" sortKey="start" sort={sort} onSort={onSort} />
          </Tr>
        </THead>
        <TBody>
          {sorted.map((r) => (
            <Tr key={r.id} interactive onClick={() => navigate(`/performance/reviews/${r.id}`)}>
              <Td className="whitespace-nowrap font-mono text-xs">{r.number}</Td>
              <Td>
                <div className="font-medium text-fg">{r.employee_name}</div>
                <div className="text-xs text-fg-muted">{r.employee_number} · {r.job_title ?? '—'}</div>
              </Td>
              <Td>{r.department_name ?? '—'}</Td>
              {showCheckpoints ? (
                <Td>
                  <div className="flex flex-wrap gap-1">
                    {r.rounds.map((c) => (
                      <span key={c.seq} className="inline-flex items-center gap-1 text-xs text-fg-muted" title={`Due ${formatDate(c.due_date)}`}>
                        {c.label}: <StageBadge stage={c.stage} />
                      </span>
                    ))}
                  </div>
                </Td>
              ) : <Td>{r.current_round ?? '—'}</Td>}
              <Td><ReviewStatus row={r} /></Td>
              <Td className="whitespace-nowrap">{r.due_date ? formatDate(r.due_date) : '—'}</Td>
              <Td>{r.waiting_on ?? '—'}</Td>
              {showReviewer && <Td>{r.entered_by_hr ? `${r.reviewer_name ?? '—'} (entered by HR)` : r.reviewer_name ?? '—'}</Td>}
              <Td className="whitespace-nowrap">
                {formatDate(r.start_date)}
                {r.reason && <div className="text-xs text-fg-muted">{REASON_LABEL[r.reason]}</div>}
              </Td>
            </Tr>
          ))}
        </TBody>
      </Table>
    </TableScroll>
  )
}
