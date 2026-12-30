import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { StatCard } from '@/components/dashboard/StatCard'
import { PendingApprovals } from '@/components/dashboard/PendingApprovals'
import { ReturnRejectDialog, type DashboardDecision } from '@/components/dashboard/ReturnRejectDialog'
import { BudgetOverview } from '@/components/dashboard/BudgetOverview'
import { useDashboard } from '@/hooks/useDashboard'
import type { ApprovalItem } from '@/components/dashboard/PendingApprovals'
import type { DocumentStatus } from '@/types'
import { prService } from '@/services/pr'
import { poService } from '@/services/po'
import { paService } from '@/services/pa'
import { ActionMessages, PageTitle, errorText, useActionMessages } from '@uniops/shell'

function mapApprovals(
  items: NonNullable<ReturnType<typeof useDashboard>['data']>['pending_approvals'],
): ApprovalItem[] {
  if (!items) return []
  return items.map((item) => ({
    id: item.id,
    docType: item.doc_type as 'PR' | 'PO' | 'PA',
    number: item.number,
    title: item.title,
    requester: item.requester_name || undefined,
    department: item.dept_name || undefined,
    amount: Number(item.amount),
    currency: item.currency,
    status: item.status as DocumentStatus,
    submittedDaysAgo: item.submitted_days_ago,
    href: item.href,
    stepIdx: item.approval_step_idx ?? 0,
  }))
}

export default function ApproverDashboard() {
  const { data } = useDashboard()
  const queryClient = useQueryClient()

  const invalidateAll = () => {
    queryClient.invalidateQueries({ queryKey: ['prs'] })
    queryClient.invalidateQueries({ queryKey: ['pos'] })
    queryClient.invalidateQueries({ queryKey: ['tasks'] })
    queryClient.invalidateQueries({ queryKey: ['dashboard'] })
  }

  // A decision names the step the row shows (ISS-0450): once the document has
  // moved on, the server refuses it instead of deciding the next step.
  type Decision = { id: string; action: 'approve' | 'return' | 'reject'; comment?: string; step: number }

  const prActionMutation = useMutation({
    mutationFn: ({ id, action, comment, step }: Decision) =>
      prService.action(id, { action, comment, expected_step: step }),
    onSuccess: invalidateAll,
  })

  const poActionMutation = useMutation({
    mutationFn: ({ id, action, comment, step }: Decision) =>
      poService.action(id, { action, comment, expected_step: step }),
    onSuccess: invalidateAll,
  })

  const paActionMutation = useMutation({
    mutationFn: ({ id, action, comment, step }: Decision) =>
      paService.action(id, { action, comment, expected_step: step }),
    onSuccess: invalidateAll,
  })

  const kpi = (title: string) => data?.kpis.find((k) => k.title === title)
  const approvals = mapApprovals(data?.pending_approvals)

  const mutationFor = (docType: ApprovalItem['docType']) =>
    docType === 'PR' ? prActionMutation : docType === 'PO' ? poActionMutation : paActionMutation

  // Return / Reject open the same dialog as the detail page, with a required
  // reason, instead of acting on the first click (ISS-0177).
  const [decision, setDecision] = useState<{ item: ApprovalItem; action: DashboardDecision } | null>(null)
  const [decisionError, setDecisionError] = useState<string | null>(null)
  const approveMsgs = useActionMessages()

  const handleAction = (id: string, action: 'approve' | 'return' | 'reject') => {
    const item = approvals.find((a) => a.id === id)
    if (!item) return
    if (action === 'approve') {
      // A refused one-click Approve (already approved by someone else, a
      // budget block …) said nothing before (ISS-0452 C): show the server's
      // reason next to the list.
      mutationFor(item.docType).mutate({ id, action, step: item.stepIdx }, {
        onError: (e: unknown) =>
          approveMsgs.error(`${item.number}: ${errorText(e, 'The approval could not be recorded.')}`, undefined, `approve:${id}`),
      })
      return
    }
    setDecisionError(null)
    setDecision({ item, action })
  }

  const confirmDecision = (comment: string) => {
    if (!decision) return
    setDecisionError(null)
    mutationFor(decision.item.docType).mutate(
      { id: decision.item.id, action: decision.action, comment, step: decision.item.stepIdx },
      {
        onSuccess: () => setDecision(null),
        onError: (e: unknown) =>
          setDecisionError(errorText(e, 'The action could not be completed.')),
      },
    )
  }
  const decisionPending = decision ? mutationFor(decision.item.docType).isPending : false

  return (
    <div className="flex flex-col gap-6">
      <PageTitle>Dashboard</PageTitle>

      {/* Stats bar */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard
          title="Pending Approvals"
          value={kpi('Pending Approvals')?.value ?? '—'}
          subtitle="Awaiting your action"
          alert={kpi('Pending Approvals')?.alert}
        />
        {/* A Department Manager / Dept Admin sees their own department's POs
            (ISS-0168); the server says which in the subtitle. */}
        <StatCard title="Open POs" value={kpi('Open POs')?.value ?? '—'}
          subtitle={`In progress · ${kpi('Open POs')?.subtitle ?? 'Company-wide'}`} />
        <StatCard title="Total Committed (FY)" value={kpi('Total Committed (FY)')?.value ?? '—'}
          subtitle={`Open POs · ${kpi('Total Committed (FY)')?.subtitle ?? 'Company-wide'}`} />
        {/* Judged per cost center × account (ISS-0168); the subtitle carries the
            number of over-budget accounts behind the department count. */}
        <StatCard
          title="Over-Budget Depts"
          value={kpi('Over-Budget Depts')?.value ?? '—'}
          subtitle={kpi('Over-Budget Depts')?.subtitle ?? 'Require attention'}
          alert={kpi('Over-Budget Depts')?.alert}
        />
      </div>

      {/* Main content */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Pending approvals */}
        <div className="lg:col-span-8">
          <div className="rounded-xl bg-surface shadow-sm p-5">
            <ActionMessages {...approveMsgs.props} className="mb-4" />
            <PendingApprovals
              items={approvals}
              total={Number(kpi('Pending Approvals')?.value) || undefined}
              onApprove={(id) => handleAction(id, 'approve')}
              onReturn={(id) => handleAction(id, 'return')}
              onReject={(id) => handleAction(id, 'reject')}
            />
          </div>
        </div>

        {/* Budget overview */}
        <div className="lg:col-span-4">
          <BudgetOverview groups={data?.budget_overview?.groups} />
        </div>
      </div>

      {decision && (
        <ReturnRejectDialog
          action={decision.action}
          docType={decision.item.docType}
          number={decision.item.number}
          onConfirm={confirmDecision}
          onClose={() => setDecision(null)}
          isPending={decisionPending}
          error={decisionError}
        />
      )}
    </div>
  )
}
