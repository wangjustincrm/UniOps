import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Plus } from 'lucide-react'
import { Alert, Button, FormField, Input, LoadingState, Modal, PageHeader, SearchInput, Select, Toolbar } from '@uniops/shell'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type EmployeeHit, perfApi, previewReviewer, useProbation } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'
import { EmployeePicker } from './components/EmployeePicker'

/** PR-TRK-07: every probation review with its three checkpoints (HR). */
export default function ProbationPage() {
  const [status, setStatus] = useState('active')
  const [search, setSearch] = useState('')
  const [starting, setStarting] = useState(false)
  const { data, isLoading, error } = useProbation(status, search)
  return (
    <>
      <PageHeader title="Probation" description="Progress reviews at 4, 10 and 16 weeks, for new hires and after a transfer or promotion."
        actions={<Button size="md" onClick={() => setStarting(true)}><Plus className="h-4 w-4" />Start probation review</Button>} />
      <Toolbar className="mb-3">
        <SearchInput className="w-72" placeholder="Search employee or review number" value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="active">Open</option>
          <option value="closed">Closed</option>
          <option value="withdrawn">Withdrawn</option>
          <option value="">All</option>
        </Select>
      </Toolbar>
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={data?.items} empty="No probation reviews here." showCheckpoints />}
      {starting && <StartProbation onClose={() => setStarting(false)} />}
    </>
  )
}

function StartProbation({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [employee, setEmployee] = useState<EmployeeHit | null>(null)
  const [startDate, setStartDate] = useState('')
  const [reason, setReason] = useState('new_hire')
  const [reviewer, setReviewer] = useState<EmployeeHit | null>(null)
  const preview = useQuery({
    queryKey: ['perf', 'preview', employee?.id], enabled: !!employee,
    queryFn: () => previewReviewer(employee!.id),
  })
  const start = useMutation({
    mutationFn: () => perfApi.start({ employee_id: employee!.id, start_date: startDate || employee!.hire_date || '',
                                      reason, reviewer_employee_id: reviewer?.id ?? null }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['perf'] }); onClose(); navigate(`/performance/reviews/${r.id}`) },
  })
  const p = preview.data
  const date = startDate || employee?.hire_date || ''
  const needsReviewer = !!p && !p.reviewer && !reviewer
  return (
    <Modal open onClose={onClose} busy={start.isPending} title="Start probation review"
      description="Checkpoints are set at 4, 10 and 16 weeks after the start date."
      footer={<>
        <Button variant="secondary" size="md" onClick={onClose} disabled={start.isPending}>Cancel</Button>
        <Button size="md" disabled={!employee || !date || needsReviewer || start.isPending} onClick={() => start.mutate()}>
          {start.isPending ? 'Starting…' : 'Start review'}
        </Button>
      </>}>
      <div className="space-y-4">
        <FormField label="Employee" required>
          <EmployeePicker value={employee} onChange={(e) => { setEmployee(e); setReviewer(null); setStartDate('') }} />
        </FormField>
        <div className="grid grid-cols-2 gap-3">
          <FormField label="Start date" required hint={employee?.hire_date && !startDate ? 'Hire date from Staff' : 'Hire date, or the date of the transfer or promotion'}>
            <Input type="date" className="w-full" value={date} onChange={(e) => setStartDate(e.target.value)} />
          </FormField>
          <FormField label="Reason" required>
            <Select className="w-full" value={reason} onChange={(e) => setReason(e.target.value)}>
              <option value="new_hire">New hire</option>
              <option value="transfer">Transfer</option>
              <option value="promotion">Promotion</option>
            </Select>
          </FormField>
        </div>
        {employee && (preview.isLoading ? <LoadingState label="Finding the reviewer on the Org Chart…" /> : p && (
          <div className="rounded-lg border border-line bg-surface-subtle p-3 text-sm">
            {p.reviewer ? (
              <p>Reviewer from the Org Chart: <b>{p.reviewer.name}</b>{p.reviewer.title ? ` (${p.reviewer.title})` : ''}
                {!p.reviewer.has_sign_in && <span className="text-warning-fg"> — no UniOps sign-in: HR will enter this review from paper.</span>}</p>
            ) : <p className="text-warning-fg">{p.problem} Choose the reviewer below.</p>}
            <p className="mt-1 text-fg-muted">Department manager: {p.dept_manager?.name ?? 'not set on the Org Chart'}</p>
          </div>
        ))}
        {employee && (
          <FormField label={p?.reviewer ? 'Different reviewer (optional)' : 'Reviewer'} required={!p?.reviewer}>
            <EmployeePicker value={reviewer} onChange={setReviewer} placeholder="Search the reviewer" />
          </FormField>
        )}
        {start.error && <Alert tone="danger">{(start.error as Error).message}</Alert>}
      </div>
    </Modal>
  )
}
