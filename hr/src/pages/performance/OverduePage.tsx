import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { BellRing } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, Badge, Button, Card, Checkbox, EmptyState, LoadingState, PageHeader, TBody, THead, Table, Td, Th, Tr } from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import { FORM_LABEL, type HrReviewRow, oversightApi, useOverdue } from '@/lib/performance'
import { ReviewStatus } from './components/StageBadge'

/** PR-TRK-03: overdue reviews grouped by the person they wait on, with Remind.
 *  Also lists reviews stuck on a reviewer whose sign-in is inactive (PR-ORG-06). */
export default function OverduePage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { data, isLoading, error } = useOverdue()
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [result, setResult] = useState<string | null>(null)
  const groups = useMemo(() => {
    const m = new Map<string, HrReviewRow[]>()
    for (const r of data?.items ?? []) {
      const k = r.waiting_on ?? '—'
      m.set(k, [...(m.get(k) ?? []), r])
    }
    return [...m.entries()].sort((a, b) => b[1].length - a[1].length)
  }, [data])
  const remind = useMutation({
    mutationFn: (ids: string[]) => oversightApi.remind(ids),
    onSuccess: (r) => { setResult(`Reminder sent: ${r.tasks} task e-mail(s) for ${r.reviews} review(s).`); setPicked(new Set()); qc.invalidateQueries({ queryKey: ['perf'] }) },
  })
  const toggle = (ids: string[], on: boolean) => setPicked((s) => {
    const n = new Set(s)
    ids.forEach((id) => (on ? n.add(id) : n.delete(id)))
    return n
  })
  const all = (data?.items ?? []).map((r) => r.id)
  return (
    <>
      <PageHeader title="Overdue" description="Every open review past its due date, or waiting on a reviewer whose sign-in is inactive, by the person it is waiting on. A reminder sends their task e-mail again; for an inactive reviewer, open the review and change the reviewer."
        actions={<>
          <Button variant="secondary" size="md" disabled={!picked.size || remind.isPending} onClick={() => remind.mutate([...picked])}>
            <BellRing className="h-4 w-4" />Remind selected ({picked.size})
          </Button>
          <Button size="md" disabled={!all.length || remind.isPending} onClick={() => remind.mutate(all)}>
            <BellRing className="h-4 w-4" />Remind all
          </Button>
        </>} />
      {result && <Alert tone="success" className="mb-3">{result}</Alert>}
      {(error || remind.error) && <Alert tone="danger" className="mb-3">{((error || remind.error) as Error).message}</Alert>}
      {!!data?.no_manager.length && (
        <Alert tone="warning" className="mb-3">
          Departments with no manager to receive the weekly summary: {data.no_manager.map((d) => `${d.department} (${d.reviews})`).join(', ')}. Set the department's head on the Org Chart, with an active sign-in; reviews already started keep the manager they started with.
        </Alert>
      )}
      {isLoading ? <LoadingState /> : groups.length === 0 ? <EmptyState title="Nothing is overdue." /> : (
        <div className="space-y-4">
          {groups.map(([who, rows]) => (
            <Card key={who} className="overflow-hidden">
              <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
                <Checkbox label={<span className="font-semibold text-fg">{who} <span className="font-normal text-fg-muted">· {rows.length}</span></span>}
                  checked={rows.every((r) => picked.has(r.id))} onChange={(e) => toggle(rows.map((r) => r.id), e.target.checked)} />
              </div>
              <Table density="compact">
                <THead><Tr><Th /><Th>Employee</Th><Th>Review</Th><Th>Form</Th><Th>Status</Th><Th>Due</Th><Th align="right">Days overdue</Th></Tr></THead>
                <TBody>
                  {rows.map((r) => (
                    <Tr key={r.id}>
                      <Td><Checkbox aria-label={`Select ${r.employee_name}`} checked={picked.has(r.id)} onChange={(e) => toggle([r.id], e.target.checked)} /></Td>
                      <Td><button type="button" className="text-left font-medium text-primary-700 hover:underline" onClick={() => navigate(`/performance/reviews/${r.id}`)}>{r.employee_name}</button>
                        <div className="text-xs text-fg-muted">{r.employee_number} · {r.department_name ?? '—'}</div></Td>
                      <Td className="font-mono text-xs">{r.number}</Td>
                      <Td>{FORM_LABEL[r.form] ?? r.form}</Td>
                      <Td><ReviewStatus row={r} /></Td>
                      <Td className="whitespace-nowrap">{r.due_date ? formatDate(r.due_date) : '—'}</Td>
                      <Td align="right" className="font-medium text-danger-fg">
                        {r.overdue_days || null}
                        {r.reviewer_inactive && <Badge variant="warning" className="ml-2">Reviewer's sign-in inactive</Badge>}
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              </Table>
            </Card>
          ))}
        </div>
      )}
    </>
  )
}
