import { useState, type ChangeEvent } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { IconButton, PageTitle, PageDescription, useReplaceTab, Textarea, Card, docTabTitle } from '@uniops/shell'
import { ArrowLeft, Info } from 'lucide-react'
import { epmsRoutes } from '@/app/routes'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { formatAmount } from '@/lib/utils'
import { useUpdatePa } from '@/hooks/usePas'
import { paService, type ApiPa } from '@/services/pa'
import { useAuthStore } from '@/stores/auth.store'
import { canSubmitDocument } from '@/lib/documentActions'

/** Title / notes only — everything else on a Freight PA comes from its invoices. */
export function FreightPaEditForm({ pa }: { pa: ApiPa }) {
  const replaceTab = useReplaceTab(epmsRoutes)
  const queryClient = useQueryClient()
  useDocTabTitle(docTabTitle('PA', { loading: false, found: true, number: pa.pa_number, prefix: 'Edit ' }))
  const updatePa = useUpdatePa()
  // Save & Submit only for the creator or a System Admin (ISS-0245).
  const { user } = useAuthStore()
  const maySubmit = canSubmitDocument(pa, user ?? {})
  const [title, setTitle] = useState(pa.title)
  const [notes, setNotes] = useState(pa.notes ?? '')
  const [submitting, setSubmitting] = useState(false)
  // A refused submit is shown next to the buttons, not in a pop-up (ISS-0166).
  const [submitError, setSubmitError] = useState<string | null>(null)
  const busy = updatePa.isPending || submitting

  if (!['draft', 'returned'].includes(pa.status)) {
    return (
      <div className="flex flex-col items-center justify-center py-24">
        <p className="text-fg-muted">This PA cannot be edited.</p>
        <BackLink to={`/pa/${pa.id}`} className="mt-4"><Button variant="secondary">Back</Button></BackLink>
      </div>
    )
  }

  const save = async (andSubmit: boolean) => {
    if (busy || !title.trim()) return
    try {
      // Only title + notes: the backend 422s on any other field for a Freight PA.
      // Notes are sent as '' (not omitted) when cleared, so clearing sticks.
      await updatePa.mutateAsync({ id: pa.id, body: { title: title.trim(), notes: notes.trim() } })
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
          <PageTitle>Edit Freight PA</PageTitle>
          <PageDescription>
            {pa.pa_number} · {pa.status === 'returned' ? 'Returned — revise and resubmit' : 'Draft'} · {formatAmount(Number(pa.payment_amount), pa.currency)}
          </PageDescription>
        </div>
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-primary-100 bg-primary-50 px-4 py-3 text-xs text-primary-800">
        <Info className="h-4 w-4 shrink-0 mt-px" />
        <span>
          Amounts, invoices and the cost-center split come from the courier invoices on the Freight page.
          To change them, cancel this PA, reopen the invoice there, fix the matching and raise a new PA.
        </span>
      </div>

      <Card className="p-5 flex flex-col gap-4">
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Title *</label>
          <Input value={title} onChange={(e: ChangeEvent<HTMLInputElement>) => setTitle(e.target.value)} maxLength={255} />
        </div>
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Notes</label>
          <Textarea rows={4} value={notes} onChange={(e) => setNotes(e.target.value)}
            className="w-full resize-none" />
        </div>
      </Card>

      <div data-assistant-clear className="flex justify-end gap-2">
        <Button variant="secondary" onClick={() => replaceTab(`/pa/${pa.id}`)} disabled={busy}>Cancel</Button>
        <Button variant="secondary" onClick={() => save(false)} disabled={busy || !title.trim()}>
          {updatePa.isPending && !submitting ? 'Saving…' : 'Save Draft'}
        </Button>
        {maySubmit && (
          <Button onClick={() => save(true)} disabled={busy || !title.trim()}>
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
