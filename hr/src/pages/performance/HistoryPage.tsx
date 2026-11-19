import { useNavigate, useParams } from 'react-router-dom'
import { Alert, Card, DescriptionList, EmptyState, LoadingState, PageHeader, TBody, THead, Table, TableScroll, Td, Th, Tr } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { CYCLE_TYPE_LABEL, OUTCOME_LABEL, useHistory } from '@/lib/performance'
import { ReviewStatus } from './components/StageBadge'

const TYPE_LABEL: Record<string, string> = { ...CYCLE_TYPE_LABEL, probation: 'Probation' }

/** PR-TRK-08: an employee's reviews across cycles, with the result of each. */
export default function HistoryPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { data, isLoading, error } = useHistory(id)
  if (isLoading) return <LoadingState />
  if (error || !data) return <Alert tone="danger">{(error as Error)?.message ?? 'Not found'}</Alert>
  const e = data.employee
  return (
    <>
      <PageHeader title={`${e.name} — review history`} description="Every review of this employee: probation, semi-annual, annual. Used for promotion and discipline decisions." />
      <Card className="mb-4 p-4">
        <DescriptionList columns={4} items={[
          { label: 'Employee number', value: e.employee_number }, { label: 'Job title', value: e.job_title },
          { label: 'Hire date', value: e.hire_date ? formatDate(e.hire_date) : null }, { label: 'Status', value: e.status },
        ]} />
      </Card>
      {data.items.length === 0 ? <EmptyState title="No reviews yet." /> : (
        <TableScroll>
          <Table>
            <THead><Tr><Th>Review</Th><Th>Type</Th><Th>Period</Th><Th>Reviewer</Th><Th>Status</Th><Th>Result</Th><Th>Outcome</Th></Tr></THead>
            <TBody>
              {data.items.map((r) => (
                <Tr key={r.id} interactive onClick={() => navigate(`/performance/reviews/${r.id}`)}>
                  <Td className="font-mono text-xs">{r.number}</Td>
                  <Td>{TYPE_LABEL[r.type] ?? r.type}</Td>
                  <Td className="whitespace-nowrap">{formatDate(r.start_date)}{r.period_end ? ` – ${formatDate(r.period_end)}` : ''}</Td>
                  <Td>{r.reviewer_name ?? '—'}</Td>
                  <Td><ReviewStatus row={r} /></Td>
                  <Td>{r.result?.label ? <>{r.result.label}{r.result.checkpoint && r.type === 'probation' ? <span className="text-xs text-fg-muted"> ({r.result.checkpoint})</span> : null}</> : '—'}</Td>
                  <Td>{r.outcome ? OUTCOME_LABEL[r.outcome] : '—'}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
      )}
    </>
  )
}
