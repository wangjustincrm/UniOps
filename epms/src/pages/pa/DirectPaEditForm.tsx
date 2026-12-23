import { useState, type ChangeEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { IconButton, PageTitle, PageDescription, useReplaceTab, Select, Textarea, Card, docTabTitle } from '@uniops/shell'
import { ArrowLeft, Info } from 'lucide-react'
import { epmsRoutes } from '@/app/routes'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { BudgetAccountCascade } from '@/components/budget/BudgetAccountCascade'
import { DirectPaBudgetPanel } from '@/components/pa/DirectPaBudgetPanel'
import { formatAmount } from '@/lib/utils'
import { useDepartments } from '@/hooks/useDepartments'
import { useUpdatePa } from '@/hooks/usePas'
import { paService, type ApiPa } from '@/services/pa'
import { useAuthStore } from '@/stores/auth.store'
import { canSubmitDocument } from '@/lib/documentActions'

/** Direct PA: amounts and invoices come from the invoices it pays (epms-api
 *  rejects them on PATCH); what it is charged to, the reason and the title are
 *  editable while it is a draft or returned. */
export function DirectPaEditForm({ pa }: { pa: ApiPa }) {
  const replaceTab = useReplaceTab(epmsRoutes)
  const queryClient = useQueryClient()
  useDocTabTitle(docTabTitle('PA', { loading: false, found: true, number: pa.pa_number, prefix: 'Edit ' }))
  const updatePa = useUpdatePa()
  // Save & Submit only for the creator or a System Admin (ISS-0245).
  const { user } = useAuthStore()
  const maySubmit = canSubmitDocument(pa, user ?? {})
  const { data: deptData } = useDepartments()
  const departments = (deptData?.items ?? []).filter((d) => d.is_active || d.id === pa.department_id)
  const [title, setTitle] = useState(pa.title)
  const [reason, setReason] = useState(pa.notes ?? '')
  const [departmentId, setDepartmentId] = useState(pa.department_id ?? '')
  const [costCenterId, setCostCenterId] = useState<string | undefined>(pa.cost_center_id ?? undefined)
  const [budgetCode, setBudgetCode] = useState(pa.budget_account_code ?? '')
  const [submitting, setSubmitting] = useState(false)
  // A refused submit is shown next to the buttons, not in a pop-up (ISS-0166).
  const [submitError, setSubmitError] = useState<string | null>(null)
  const busy = updatePa.isPending || submitting
  const complete = !!title.trim() && !!reason.trim() && !!departmentId && !!costCenterId && !!budgetCode

  if (!['draft', 'returned'].includes(pa.status)) {
    return (
      <div className="flex flex-col items-center justify-center py-24">
        <p className="text-fg-muted">This PA cannot be edited.</p>
        <BackLink to={`/pa/${pa.id}`} className="mt-4"><Button variant="secondary">Back</Button></BackLink>
      </div>
    )
  }

  const save = async (andSubmit: boolean) => {
    if (busy || !complete || !costCenterId) return
    try {
      await updatePa.mutateAsync({ id: pa.id, body: {
        title: title.trim(), notes: reason.trim(), department_id: departmentId,
        cost_center_id: costCenterId, budget_account_code: budgetCode,
      } })
      if (andSubmit) {
        setSubmitting(true)
        setSubmitError(null)
        try {
          await paService.action(pa.id, { action: 'submit' })
        } catch (e) {
          setSubmitError(e instanceof Error ? e.message : 'Could not submit the PA')
          return
        } finally {
          setSubmitting(false)
        }
        await queryClient.invalidateQueries({ queryKey: ['pas'] })
        await queryClient.invalidateQueries({ queryKey: ['tasks'] })
      }
      replaceTab(`/pa/${pa.id}`)
    } catch {
      // the refusal shows below the buttons from updatePa's error state
    }
  }

  return (
    <div className="flex flex-col gap-6 max-w-3xl">
      <div className="flex items-center gap-3">
        <IconButton label="Back" variant="subtle" size="icon-sm" onClick={() => replaceTab(`/pa/${pa.id}`)} icon={<ArrowLeft className="h-5 w-5" />} />
        <div>
          <PageTitle>Edit Direct PA</PageTitle>
          <PageDescription>
            {pa.pa_number} · {pa.status === 'returned' ? 'Returned — revise and resubmit' : 'Draft'} · {formatAmount(Number(pa.payment_amount), pa.currency)}
          </PageDescription>
        </div>
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-primary-100 bg-primary-50 px-4 py-3 text-xs text-primary-800">
        <Info className="h-4 w-4 shrink-0 mt-px" />
        <span>
          Amounts and invoices come from the invoices this PA pays. To change them, cancel this PA, correct
          the invoice and raise a new Direct PA.
        </span>
      </div>

      <Card className="p-5 flex flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Title *</label>
          <Input value={title} onChange={(e: ChangeEvent<HTMLInputElement>) => setTitle(e.target.value)} maxLength={255} />
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Reason for payment *</label>
          <Textarea rows={4} value={reason} onChange={(e) => setReason(e.target.value)}
            className="w-full resize-none" />
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Department *</label>
          <Select value={departmentId} onChange={(e) => setDepartmentId(e.target.value)} className="w-full">
            <option value="">Select department…</option>
            {departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Cost Center & Budget Account *</label>
          <BudgetAccountCascade
            departmentId={departmentId || undefined}
            costCenterId={costCenterId}
            budgetCode={budgetCode}
            onChange={(next) => { setCostCenterId(next.costCenterId); setBudgetCode(next.budgetCode) }}
          />
        </div>
        <DirectPaBudgetPanel costCenterId={costCenterId} budgetCode={budgetCode}
          amount={Number(pa.subtotal)} currency={pa.currency} />
      </Card>

      <div data-assistant-clear className="flex justify-end gap-2">
        <Button variant="secondary" onClick={() => replaceTab(`/pa/${pa.id}`)} disabled={busy}>Cancel</Button>
        <Button variant="secondary" onClick={() => save(false)} disabled={busy || !complete}>
          {updatePa.isPending && !submitting ? 'Saving…' : 'Save Draft'}
        </Button>
        {maySubmit && (
          <Button onClick={() => save(true)} disabled={busy || !complete}>
            {submitting ? 'Submitting…' : 'Save & Submit'}
          </Button>
        )}
      </div>
      {!maySubmit && (
        <p className="text-right text-xs text-fg-muted">
          Only {pa.created_by_name ?? 'the creator'} or a System Admin can submit this PA.
        </p>
      )}
      {updatePa.isError && (
        <p role="alert" className="text-right text-sm text-danger-fg">
          {updatePa.error instanceof Error && updatePa.error.message
            ? updatePa.error.message : 'Failed to update payment application'}
        </p>
      )}
      {submitError && (
        <p role="alert" className="text-right text-sm text-danger-fg">
          Saved as a draft but not submitted: {submitError}
        </p>
      )}
    </div>
  )
}
